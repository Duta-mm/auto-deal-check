"""FastAPI application serving the AUTO DEAL CHECK MVP calculator API and UI."""

from __future__ import annotations

import base64
import hmac
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from backend.ai.advisor import (
    MAX_IMAGE_BASE64_LEN,
    MAX_IMAGES,
    analyze_deal,
    check_gemini_status,
    load_dotenv_file,
)
from backend.auctions.decoder import smart_analyze_input, validate_allowed_photo_url
from backend.auctions.recalls import get_vehicle_recalls
from backend.auctions.fees import (
    AuctionHouse,
    BidMode,
    get_buyer_profiles_catalog,
)
from backend.calculators.import_calculator import (
    DEFAULT_CALCULATOR_CONFIG,
    ImportCalculationRequest,
    calculate_import_cost,
)
from backend.calculators.repair import DAMAGE_TYPE_LABELS_KA, DamageType
from backend.customs.georgia import FuelType
from backend.leads.storage import (
    CONTACT_CHANNEL_LABELS,
    DEFAULT_DB_PATH,
    get_analytics_stats,
    list_leads,
    normalize_contact_channel,
    normalize_event_name,
    normalize_georgian_phone,
    save_analytics_event,
    save_lead,
    send_telegram_notification,
)
from backend.market.comparison import compare_with_georgian_market, get_vehicle_presets
from backend.market.fx import (
    clear_fx_cache,
    get_cached_usd_to_gel_rate,
    get_usd_to_gel_rate,
)
from backend.market.live_search import search_live_georgian_listings
from backend.market.recommender import recommend_cars
from backend.market.reliability import get_model_reliability
from backend.market.search import resolve_vehicle_query
from backend.shipping.rates import (
    DEFAULT_SHIPPING_CONFIG,
    DestinationPort,
    USPort,
    VehicleSize,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_INDEX = PROJECT_ROOT / "frontend" / "index.html"

_US_PORT_LABELS: dict[USPort, str] = {
    USPort.SAVANNAH: "Savannah, GA",
    USPort.NEW_YORK: "New York / NJ",
    USPort.HOUSTON: "Houston, TX",
    USPort.LOS_ANGELES: "Los Angeles, CA",
}

app = FastAPI(
    title="AUTO DEAL CHECK API",
    description="US auction (Copart / IAAI) to Georgia vehicle import cost calculator.",
    version="0.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SlidingWindowRateLimiter:
    """Lightweight in-memory per-IP sliding-window rate limiter."""

    def __init__(self, max_requests: int = 20, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, *, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(current)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


LEADS_DB_PATH: Path = DEFAULT_DB_PATH


def _is_trust_proxy_enabled() -> bool:
    load_dotenv_file()
    return os.environ.get("TRUST_PROXY_HEADERS", "false").strip().lower() in ("1", "true", "yes")


def _get_daily_ai_limit() -> int:
    load_dotenv_file()
    raw = os.environ.get("DAILY_AI_LIMIT", "250").strip()
    try:
        val = int(raw)
        return val if val > 0 else 250
    except ValueError:
        return 250


def _get_client_ip(request: Request) -> str:
    """Return real client IP; trust ``X-Forwarded-For`` only when explicitly enabled."""
    if _is_trust_proxy_enabled():
        forwarded = request.headers.get("x-forwarded-for", "").strip()
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class DailyAiQuotaTracker:
    """Global UTC-day request cap protecting external AI/search API budget."""

    def __init__(self, daily_limit: int | None = None) -> None:
        self._explicit_limit = daily_limit
        self._lock = threading.Lock()
        self._day: str = self._today_utc()
        self._count: int = 0

    @staticmethod
    def _today_utc(now_utc: datetime | None = None) -> str:
        dt = now_utc if now_utc is not None else datetime.now(timezone.utc)
        return dt.strftime("%Y-%m-%d")

    @property
    def limit(self) -> int:
        return self._explicit_limit if self._explicit_limit is not None else _get_daily_ai_limit()

    def consume(self, *, now_utc: datetime | None = None) -> bool:
        today = self._today_utc(now_utc)
        cap = self.limit
        with self._lock:
            if today != self._day:
                self._day = today
                self._count = 0
            if self._count >= cap:
                return False
            self._count += 1
            return True

    def status(self, *, now_utc: datetime | None = None) -> dict[str, Any]:
        today = self._today_utc(now_utc)
        with self._lock:
            count = self._count if today == self._day else 0
        return {"day_utc": today, "used": count, "limit": self.limit}

    def reset(self) -> None:
        with self._lock:
            self._day = self._today_utc()
            self._count = 0


ai_rate_limiter = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)
events_rate_limiter = SlidingWindowRateLimiter(max_requests=120, window_seconds=60.0)
leads_rate_limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60.0)
recalls_rate_limiter = SlidingWindowRateLimiter(max_requests=30, window_seconds=60.0)
daily_ai_quota = DailyAiQuotaTracker()
recommend_daily_quota = DailyAiQuotaTracker()

_GA4_ID_RE = re.compile(r"^G-[A-Z0-9]{6,16}$")


def _get_ga4_measurement_id() -> str | None:
    load_dotenv_file()
    raw = os.environ.get("GA4_MEASUREMENT_ID", "").strip().upper()
    if raw and _GA4_ID_RE.match(raw):
        return raw
    return None


def _get_whatsapp_number() -> str | None:
    load_dotenv_file()
    digits = re.sub(r"\D+", "", os.environ.get("WHATSAPP_NUMBER", "").strip())
    if 8 <= len(digits) <= 15:
        return digits
    return None


def _verify_admin_key(x_admin_key: str | None) -> None:
    load_dotenv_file()
    expected_key = os.environ.get("ADMIN_API_KEY", "").strip()
    if not expected_key:
        raise HTTPException(
            status_code=403,
            detail="ADMIN_API_KEY არ არის კონფიგურირებული სერვერზე.",
        )
    if not x_admin_key or not hmac.compare_digest(x_admin_key.strip(), expected_key):
        raise HTTPException(
            status_code=401,
            detail="არასწორი ან არმითითებული X-Admin-Key.",
        )


def _enforce_rate_limit(
    request: Request,
    *,
    quota_tracker: DailyAiQuotaTracker | None = None,
) -> None:
    client_ip = _get_client_ip(request)
    if not ai_rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=429,
            detail="მოთხოვნების ლიმიტი ამოიწურა (მაქს. 20 მოთხოვნა წუთში). გთხოვთ სცადოთ ცოტა მოგვიანებით.",
        )
    tracker = quota_tracker if quota_tracker is not None else daily_ai_quota
    if not tracker.consume():
        raise HTTPException(
            status_code=429,
            detail="დღიური AI მოთხოვნების ლიმიტი ამოიწურა. გთხოვთ სცადოთ ხვალ.",
        )


MIN_BID_USD = 500.0
MAX_BID_USD = 150_000.0
MIN_BUDGET_USD = 3_000.0
MAX_BUDGET_USD = 200_000.0


class CalculatePayload(BaseModel):
    """Validated HTTP request body for ``POST /api/calculate``."""

    vehicle_label: str | None = Field(default=None, max_length=120)
    make: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=80)
    auction: AuctionHouse
    hammer_price_usd: float
    origin_state: str = Field(min_length=1, max_length=16)

    @field_validator("hammer_price_usd")
    @classmethod
    def validate_hammer_price(cls, value: float) -> float:
        if value < MIN_BID_USD or value > MAX_BID_USD:
            raise ValueError("აუქციონის ფსონი უნდა იყოს $500-დან $150,000-მდე.")
        return value
    model_year: int = Field(ge=1900, le=2100)
    engine_cc: int = Field(ge=0, le=15000)
    fuel_type: FuelType
    destination_port: DestinationPort = DestinationPort.POTI
    vehicle_size: VehicleSize = VehicleSize.SEDAN
    is_operable: bool = True
    is_clean_title: bool = False
    buyer_profile: str | None = Field(default=None, max_length=40)
    bid_mode: BidMode = BidMode.LIVE
    is_right_hand_drive: bool = False
    is_converted_steering: bool = False
    usd_to_gel_rate: float | None = Field(default=None, gt=0)
    broker_fee_usd: float | None = Field(default=None, ge=0)
    storage_fee_usd: float = Field(default=0.0, ge=0)
    local_delivery_usd: float | None = Field(default=None, ge=0)
    repair_low_usd: float | None = Field(default=None, ge=0)
    repair_mid_usd: float = Field(default=0.0, ge=0)
    repair_high_usd: float | None = Field(default=None, ge=0)
    repair_notes: str = Field(default="", max_length=500)
    damage_type: DamageType | None = None
    airbags_deployed: bool = False
    use_damage_estimate: bool = False
    declaration_year: int | None = Field(default=None, ge=2000, le=2100)
    custom_market_price_usd: float | None = Field(default=None, gt=0)


class SmartFillPayload(BaseModel):
    """Request body for ``POST /api/smart-fill`` (VIN or Copart/IAAI URL)."""

    input_text: str = Field(min_length=1, max_length=500)


class AiImagePayload(BaseModel):
    """Single base64-encoded image attachment for AI review."""

    data_base64: str = Field(min_length=1, max_length=MAX_IMAGE_BASE64_LEN)
    mime_type: str = Field(min_length=1, max_length=50)


class AiReviewPayload(CalculatePayload):
    """Request body for ``POST /api/ai-review``."""

    listing_notes: str = Field(default="", max_length=2000)
    images: list[AiImagePayload] = Field(default_factory=list, max_length=MAX_IMAGES)
    photo_urls: list[str] = Field(default_factory=list, max_length=MAX_IMAGES)


class RecommendPayload(BaseModel):
    """Request body for ``POST /api/recommend``."""

    query: str = Field(default="", max_length=500)
    total_budget_usd: float | None = Field(default=None, gt=0, le=250000)
    body_type: str | None = Field(default=None, max_length=20)
    fuel_type: str | None = Field(default=None, max_length=20)
    usd_to_gel_rate: float | None = Field(default=None, gt=0)


class LiveListingsPayload(BaseModel):
    """Request body for ``POST /api/market/live-listings``."""

    make: str = Field(min_length=1, max_length=60)
    model: str = Field(min_length=1, max_length=80)
    year: int | None = Field(default=None, ge=1990, le=2030)


class LeadPayload(BaseModel):
    """Validated request body for ``POST /api/leads``."""

    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=9, max_length=32)
    comment: str = Field(default="", max_length=500)
    contact_channel: str = Field(default="whatsapp", max_length=20)
    website: str = Field(default="", max_length=200)
    make: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=80)
    year: int | None = Field(default=None, ge=1900, le=2100)
    engine_cc: int | None = Field(default=None, ge=0, le=15000)
    fuel_type: str | None = Field(default=None, max_length=30)
    auction: str | None = Field(default=None, max_length=20)
    bid_usd: float | None = Field(default=None, ge=0)
    target_budget_usd: float | None = Field(default=None, ge=0)
    estimated_total_usd: float | None = Field(default=None, ge=0)
    us_state: str | None = Field(default=None, max_length=16)
    lot_url: str | None = Field(default=None, max_length=500)
    vin: str | None = Field(default=None, max_length=32)
    consent_accepted: bool

    @field_validator("lot_url")
    @classmethod
    def validate_lot_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not cleaned.lower().startswith(("https://", "http://")):
            return None
        return cleaned

    @field_validator("vin")
    @classmethod
    def validate_vin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = re.sub(r"[^A-Za-z0-9]", "", value).upper()
        return cleaned[:32] if cleaned else None

    @field_validator("contact_channel")
    @classmethod
    def validate_contact_channel(cls, value: str) -> str:
        return normalize_contact_channel(value)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("სახელი უნდა შეიცავდეს მინიმუმ 2 სიმბოლოს.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return normalize_georgian_phone(value)

    @field_validator("consent_accepted")
    @classmethod
    def validate_consent(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("აუცილებელია მონაცემთა გადაცემაზე თანხმობის მონიშვნა.")
        return value


class EventPayload(BaseModel):
    """Lightweight funnel analytics event payload for ``POST /api/events``."""

    event_name: str = Field(min_length=1, max_length=64)
    source: str | None = Field(default="direct", max_length=100)
    referrer: str | None = Field(default=None, max_length=500)
    meta: dict[str, Any] = Field(default_factory=dict)
    session_id: str | None = Field(default=None, max_length=80)

    @field_validator("event_name")
    @classmethod
    def validate_event_name(cls, value: str) -> str:
        return normalize_event_name(value)


class MaxBidPayload(BaseModel):
    """Request body for ``POST /api/max-bid`` (reverse calculator from total budget)."""

    target_total_budget_usd: float = Field(gt=0, le=MAX_BUDGET_USD)
    vehicle_label: str | None = Field(default=None, max_length=120)

    @field_validator("target_total_budget_usd")
    @classmethod
    def validate_target_budget(cls, value: float) -> float:
        if value <= 0 or value > MAX_BUDGET_USD:
            raise ValueError("სრული ბიუჯეტი უნდა იყოს $3,000-დან $200,000-მდე.")
        return value
    make: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=80)
    auction: AuctionHouse = AuctionHouse.COPART
    origin_state: str = Field(min_length=1, max_length=16)
    model_year: int = Field(ge=1900, le=2100)
    engine_cc: int = Field(ge=0, le=15000)
    fuel_type: FuelType
    destination_port: DestinationPort = DestinationPort.POTI
    vehicle_size: VehicleSize = VehicleSize.SEDAN
    is_operable: bool = True
    is_clean_title: bool = False
    buyer_profile: str | None = Field(default=None, max_length=40)
    bid_mode: BidMode = BidMode.LIVE
    is_right_hand_drive: bool = False
    is_converted_steering: bool = False
    usd_to_gel_rate: float | None = Field(default=None, gt=0)
    broker_fee_usd: float | None = Field(default=None, ge=0)
    storage_fee_usd: float = Field(default=0.0, ge=0)
    local_delivery_usd: float | None = Field(default=None, ge=0)
    repair_low_usd: float | None = Field(default=None, ge=0)
    repair_mid_usd: float = Field(default=0.0, ge=0)
    repair_high_usd: float | None = Field(default=None, ge=0)
    repair_notes: str = Field(default="", max_length=500)
    damage_type: DamageType | None = None
    airbags_deployed: bool = False
    use_damage_estimate: bool = False
    declaration_year: int | None = Field(default=None, ge=2000, le=2100)
    custom_market_price_usd: float | None = Field(default=None, gt=0)


def _extract_make_model(
    make: str | None,
    model: str | None,
    vehicle_label: str | None,
) -> tuple[str | None, str | None]:
    if make or model:
        return (make.strip() if make else None, model.strip() if model else None)
    if vehicle_label and vehicle_label.strip():
        parts = vehicle_label.strip().split(maxsplit=1)
        if len(parts) == 2:
            return parts[0], parts[1]
        return parts[0], None
    return None, None


@app.get("/", include_in_schema=False)
def serve_frontend() -> Any:
    """Serve the single-file MVP calculator web UI with optional cached NBG rate and GA4."""
    if not FRONTEND_INDEX.is_file():
        raise HTTPException(status_code=404, detail="frontend/index.html not found.")
    ga4_id = _get_ga4_measurement_id()
    cached_fx = get_cached_usd_to_gel_rate()
    if not ga4_id and cached_fx is None:
        return FileResponse(FRONTEND_INDEX, media_type="text/html; charset=utf-8")

    html = FRONTEND_INDEX.read_text(encoding="utf-8")
    if cached_fx is not None and cached_fx.source == "nbg":
        tbilisi_date = datetime.now(timezone(timedelta(hours=4))).strftime("%d.%m.%Y")
        nbg_label = f"{tbilisi_date} · NBG: 1$ = {cached_fx.rate:.2f} ₾"
        html = html.replace(
            '<span id="nbgText">NBG კურსი იტვირთება...</span>',
            f'<span id="nbgText">{nbg_label}</span>',
            1,
        )
    if ga4_id:
        ga_snippet = (
            f'<script async src="https://www.googletagmanager.com/gtag/js?id={ga4_id}"></script>\n'
            "  <script>\n"
            "    window.dataLayer = window.dataLayer || [];\n"
            "    function gtag(){dataLayer.push(arguments);}\n"
            "    gtag('js', new Date());\n"
            f"    gtag('config', '{ga4_id}');\n"
            "  </script>\n"
            "</head>"
        )
        if "</head>" in html:
            html = html.replace("</head>", ga_snippet, 1)
    return HTMLResponse(content=html, media_type="text/html; charset=utf-8")


@app.get("/og-image.png", include_in_schema=False)
def serve_og_image() -> Any:
    """Serve static 1200x630 OpenGraph preview card for WhatsApp/Facebook sharing."""
    og_path = FRONTEND_INDEX.parent / "og-image.png"
    if not og_path.is_file():
        raise HTTPException(status_code=404, detail="og-image.png not found.")
    return FileResponse(og_path, media_type="image/png")


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok"}


@app.get("/api/presets")
def get_presets() -> dict[str, Any]:
    """Return popular US-import vehicle presets for 1-click calculator fill."""
    return {"presets": get_vehicle_presets()}


@app.get("/api/options")
def get_options() -> dict[str, Any]:
    """Return dropdown options and live NBG USD/GEL exchange rate."""
    fx = get_usd_to_gel_rate()
    states = [
        {
            "code": rate.state,
            "exit_port": rate.exit_port.value,
            "exit_port_label": _US_PORT_LABELS[rate.exit_port],
            "inland_low_usd": rate.low_usd,
            "inland_mid_usd": rate.mid_usd,
            "inland_high_usd": rate.high_usd,
        }
        for _, rate in sorted(DEFAULT_SHIPPING_CONFIG.inland_rates.items())
    ]

    return {
        "states": states,
        "auctions": [
            {"value": AuctionHouse.COPART.value, "label": "Copart"},
            {"value": AuctionHouse.IAAI.value, "label": "IAAI"},
        ],
        "fuel_types": [
            {"value": FuelType.PETROL.value, "label": "ბენზინი"},
            {"value": FuelType.DIESEL.value, "label": "დიზელი"},
            {"value": FuelType.HYBRID.value, "label": "ჰიბრიდი"},
            {"value": FuelType.ELECTRIC.value, "label": "ელექტრო"},
        ],
        "vehicle_sizes": [
            {"value": VehicleSize.SEDAN.value, "label": "სედანი / ჰეჩბექი"},
            {"value": VehicleSize.SUV.value, "label": "SUV / კროსოვერი"},
            {"value": VehicleSize.PICKUP.value, "label": "პიკაპი / დიდი SUV"},
        ],
        "ports": [
            {"value": DestinationPort.POTI.value, "label": "ფოთი"},
            {"value": DestinationPort.BATUMI.value, "label": "ბათუმი"},
        ],
        "damage_types": [
            {"value": d.value, "label": DAMAGE_TYPE_LABELS_KA[d]}
            for d in DamageType
        ],
        "buyer_profiles": get_buyer_profiles_catalog(),
        "bid_modes": [
            {"value": BidMode.LIVE.value, "label": "Live Bid"},
            {"value": BidMode.PRE_BID.value, "label": "Pre-bid"},
        ],
        "default_usd_to_gel_rate": fx.rate,
        "rate_source": fx.source,
        "rate_date": fx.currency_date,
        "whatsapp_number": _get_whatsapp_number(),
        "default_declaration_year": DEFAULT_CALCULATOR_CONFIG.customs_config.default_declaration_year,
    }


@app.get("/api/fx/refresh")
def refresh_fx_rate() -> dict[str, Any]:
    """Clear the FX cache and fetch a fresh USD/GEL rate from NBG."""
    clear_fx_cache()
    fx = get_usd_to_gel_rate(force_refresh=True)
    return {
        "usd_to_gel_rate": fx.rate,
        "rate_source": fx.source,
        "rate_date": fx.currency_date,
        "cached": fx.cached,
    }


@app.get("/api/ai/status")
def ai_status() -> dict[str, Any]:
    """Return Gemini API key load status and live connectivity diagnostic."""
    return check_gemini_status()


MAX_LOT_PHOTO_BYTES = 5 * 1024 * 1024
_LOT_PHOTO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BidCheck/1.0)",
    "Accept": "image/jpeg,image/png,image/webp,image/*;q=0.8",
}


def _fetch_lot_photo_bytes(
    raw_url: str,
    *,
    client: httpx.Client | None = None,
    timeout: float = 6.0,
) -> tuple[bytes, str]:
    """Fetch a single allowlisted Copart/IAAI image safely with SSRF and 5MB caps."""
    safe_url = validate_allowed_photo_url(raw_url)
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        current_url = safe_url
        for _ in range(3):
            with http.stream("GET", current_url, headers=_LOT_PHOTO_HEADERS) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("location") or ""
                    current_url = validate_allowed_photo_url(loc)
                    continue
                if resp.status_code != 200:
                    raise httpx.HTTPStatusError(
                        f"Upstream returned {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                ct = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                if not ct.startswith("image/"):
                    raise ValueError("მიღებული ფაილი არ არის სურათი.")
                if ct == "image/jpg":
                    ct = "image/jpeg"
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > MAX_LOT_PHOTO_BYTES:
                        raise ValueError("ფოტოს ზომა აჭარბებს 5MB ლიმიტს.")
                    chunks.append(chunk)
                return b"".join(chunks), ct
        raise ValueError("ძალიან ბევრი redirect.")
    finally:
        if owns_client:
            http.close()


def _download_auto_lot_images(photo_urls: list[str]) -> list[dict[str, str]]:
    """Safely download up to 3 allowlisted lot photos for automatic Gemini Vision analysis."""
    collected: list[dict[str, str]] = []
    allowed_ai_mimes = {"image/jpeg", "image/png", "image/webp"}
    for raw_url in photo_urls[:MAX_IMAGES]:
        try:
            data, mime = _fetch_lot_photo_bytes(raw_url)
        except (ValueError, httpx.HTTPError):
            continue
        if mime not in allowed_ai_mimes or not data:
            continue
        collected.append(
            {
                "mime_type": mime,
                "data_base64": base64.b64encode(data).decode("ascii"),
            }
        )
    return collected


@app.get("/api/lot-photo")
def proxy_lot_photo(url: str) -> Response:
    """Allowlisted SSRF-safe proxy for Copart/IAAI lot photos (5MB cap, 1h cache)."""
    try:
        data, media_type = _fetch_lot_photo_bytes(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="ლოტის ფოტოს ჩატვირთვა ვერ მოხერხდა.") from exc
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/recalls")
def vehicle_recalls(make: str, model: str, year: int, request: Request) -> dict[str, Any]:
    """Return official US NHTSA recalls for a vehicle make, model, and year."""
    client_ip = _get_client_ip(request)
    if not recalls_rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Recall შემოწმების ლიმიტი ამოიწურა (მაქს. 30 მოთხოვნა წუთში).",
        )
    return get_vehicle_recalls(make=make, model=model, year=year)


@app.post("/api/smart-fill")
def smart_fill(payload: SmartFillPayload) -> dict[str, Any]:
    """3-layer smart extraction from Copart/IAAI URL, VIN, pasted lot text, or KA/EN car query."""
    try:
        return smart_analyze_input(payload.input_text)
    except ValueError as exc:
        match = resolve_vehicle_query(payload.input_text)
        if match is not None:
            entry = match.get("entry")
            if match["kind"] == "model" and entry is not None:
                return {
                    "ok": True,
                    "input_type": "catalog_query",
                    "source_layer": "catalog_fallback",
                    "fields": {
                        "make": entry["make"],
                        "model": entry["model"],
                        "year": match["year"] or entry["default_year"],
                        "engine_cc": entry["default_engine_cc"],
                        "fuel_type": entry["default_fuel_type"],
                        "vehicle_size": entry["default_vehicle_size"],
                        "auction": entry["default_auction"],
                        "state": entry["default_state"],
                        "hammer_price_usd": entry["default_hammer_price_usd"],
                        "repair_mid_usd": entry["default_repair_mid_usd"],
                        "primary_damage": None,
                    },
                    "photo_urls": [],
                }
            if match["kind"] == "brand":
                return {
                    "ok": True,
                    "input_type": "brand_query",
                    "source_layer": "catalog_fallback",
                    "brand_only": True,
                    "fields": {"make": match["make"], "model": None, "year": match["year"]},
                    "photo_urls": [],
                }
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _run_calculation_and_comparison(
    payload: CalculatePayload | MaxBidPayload,
    *,
    hammer_price_override: float | None = None,
    fx_override: tuple[float, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if fx_override is not None:
        fx_rate, rate_source = fx_override
    elif payload.usd_to_gel_rate is not None:
        fx_rate = payload.usd_to_gel_rate
        rate_source = "custom"
    else:
        fx = get_usd_to_gel_rate()
        fx_rate = fx.rate
        rate_source = fx.source

    hammer_price_usd = (
        float(hammer_price_override)
        if hammer_price_override is not None
        else float(getattr(payload, "hammer_price_usd"))
    )

    resolved_make, resolved_model = _extract_make_model(
        payload.make, payload.model, payload.vehicle_label
    )
    calc_request = ImportCalculationRequest(
        auction=payload.auction,
        hammer_price_usd=hammer_price_usd,
        origin_state=payload.origin_state,
        model_year=payload.model_year,
        engine_cc=payload.engine_cc,
        fuel_type=payload.fuel_type,
        destination_port=payload.destination_port,
        vehicle_size=payload.vehicle_size,
        is_operable=payload.is_operable,
        is_clean_title=payload.is_clean_title,
        buyer_profile=payload.buyer_profile,
        bid_mode=payload.bid_mode.value,
        is_right_hand_drive=payload.is_right_hand_drive,
        is_converted_steering=payload.is_converted_steering,
        usd_to_gel_rate=fx_rate,
        rate_source=rate_source,
        broker_fee_usd=payload.broker_fee_usd,
        storage_fee_usd=payload.storage_fee_usd,
        local_delivery_usd=payload.local_delivery_usd,
        repair_low_usd=payload.repair_low_usd,
        repair_mid_usd=payload.repair_mid_usd,
        repair_high_usd=payload.repair_high_usd,
        repair_notes=payload.repair_notes,
        declaration_year=payload.declaration_year,
        make=resolved_make,
        damage_type=payload.damage_type,
        airbags_deployed=payload.airbags_deployed,
        use_damage_estimate=payload.use_damage_estimate,
    )

    result = calculate_import_cost(calc_request)
    market_comparison = compare_with_georgian_market(
        import_cost_usd=result.all_in_total.mid.usd,
        make=resolved_make,
        model=resolved_model,
        year=payload.model_year,
        custom_market_price_usd=payload.custom_market_price_usd,
    )

    response = result.to_dict()
    response["rate_source"] = rate_source
    response["vehicle_label"] = payload.vehicle_label.strip() if payload.vehicle_label else None
    mc_dict = market_comparison.to_dict()
    response["market_comparison"] = mc_dict
    response["reliability"] = get_model_reliability(resolved_make, resolved_model, payload.fuel_type)
    return response, mc_dict


@app.post("/api/calculate")
def calculate(payload: CalculatePayload) -> dict[str, Any]:
    """Calculate itemized US-to-Georgia vehicle import costs and market comparison."""
    try:
        response, _ = _run_calculation_and_comparison(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return response


@app.post("/api/max-bid")
def calculate_max_bid(payload: MaxBidPayload) -> dict[str, Any]:
    """Calculate the maximum auction bid that fits inside ``target_total_budget_usd``."""
    target = round(float(payload.target_total_budget_usd), 2)

    # Fetch exchange rate ONCE before binary search (instead of ~28 lookups).
    if payload.usd_to_gel_rate is not None:
        fx_pair = (float(payload.usd_to_gel_rate), "custom")
    else:
        fx = get_usd_to_gel_rate()
        fx_pair = (fx.rate, fx.source)

    def eval_bid(bid: float) -> tuple[dict[str, Any], dict[str, Any]]:
        return _run_calculation_and_comparison(
            payload,
            hammer_price_override=bid,
            fx_override=fx_pair,
        )

    try:
        min_calc, _ = eval_bid(50.0)
        if target < MIN_BUDGET_USD or min_calc["all_in_total"]["mid"]["usd"] > target:
            return {
                "target_total_budget_usd": target,
                "fits_budget": False,
                "max_auction_bid_usd": 0.0,
                "remaining_reserve_usd": 0.0,
                "message": (
                    f"ბიუჯეტი (${target:,.0f}) არ არის საკმარისი ფიქსირებული ხარჯების "
                    f"(ტრანსპორტი, განბაჟება, რემონტი) დასაფარად."
                ),
                "calculation": None,
            }

        low = 50.0
        high = max(min(target, MAX_BID_USD), 50.0)
        best_bid = low
        for _ in range(28):
            mid = (low + high) / 2.0
            calc_mid, _ = eval_bid(mid)
            if calc_mid["all_in_total"]["mid"]["usd"] <= target:
                best_bid = mid
                low = mid
            else:
                high = mid

        snapped = max(50.0, float(int(best_bid // 50) * 50))
        final_calc, _ = eval_bid(snapped)
        while snapped > 50.0 and final_calc["all_in_total"]["mid"]["usd"] > target:
            snapped -= 50.0
            final_calc, _ = eval_bid(snapped)

        reserve = round(max(0.0, target - final_calc["all_in_total"]["mid"]["usd"]), 2)
        return {
            "target_total_budget_usd": target,
            "fits_budget": True,
            "max_auction_bid_usd": snapped,
            "remaining_reserve_usd": reserve,
            "message": None,
            "calculation": final_calc,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai-review")
def ai_review(payload: AiReviewPayload, request: Request) -> dict[str, Any]:
    """Generate a Georgian AI deal review with optional notes and up to 3 damage photos."""
    _enforce_rate_limit(request)
    try:
        calc_dict, mc_dict = _run_calculation_and_comparison(payload)
        car_data = {
            "vehicle_label": payload.vehicle_label,
            "make": payload.make,
            "model": payload.model,
            "auction": payload.auction.value,
            "buyer_profile": payload.buyer_profile,
            "bid_mode": payload.bid_mode.value,
            "origin_state": payload.origin_state,
            "model_year": payload.model_year,
            "engine_cc": payload.engine_cc,
            "fuel_type": payload.fuel_type.value,
            "destination_port": payload.destination_port.value,
            "vehicle_size": payload.vehicle_size.value,
            "is_operable": payload.is_operable,
            "is_clean_title": payload.is_clean_title,
            "is_right_hand_drive": payload.is_right_hand_drive,
            "is_converted_steering": payload.is_converted_steering,
            "damage_type": payload.damage_type.value if payload.damage_type else None,
            "airbags_deployed": payload.airbags_deployed,
        }
        images = [img.model_dump() for img in payload.images]
        if not images and payload.photo_urls:
            images = _download_auto_lot_images(payload.photo_urls)
        return analyze_deal(
            car_data=car_data,
            calculation_result=calc_dict,
            market_comparison=mc_dict,
            listing_notes=payload.listing_notes,
            images=images,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/recommend")
def recommend(payload: RecommendPayload, request: Request) -> dict[str, Any]:
    """Recommend realistic US-import vehicles fitting the user's total budget."""
    # Separate quota so /api/ai-review exhaustion never blocks budget recommendations.
    _enforce_rate_limit(request, quota_tracker=recommend_daily_quota)
    try:
        return recommend_cars(
            query=payload.query,
            total_budget_usd=payload.total_budget_usd,
            body_type=payload.body_type,
            fuel_type=payload.fuel_type,
            usd_to_gel_rate=payload.usd_to_gel_rate,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/market/live-listings")
def live_listings(payload: LiveListingsPayload, request: Request) -> dict[str, Any]:
    """Search real Georgian car listings via Gemini Google Search Grounding."""
    _enforce_rate_limit(request)
    return search_live_georgian_listings(
        make=payload.make,
        model=payload.model,
        year=payload.year,
    )


@app.post("/api/leads", status_code=201)
def create_lead(payload: LeadPayload, request: Request) -> Any:
    """Persist a broker quote request lead in SQLite and notify Telegram if configured."""
    client_ip = _get_client_ip(request)
    if not leads_rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=429,
            detail="ზედმეტად ბევრი მოთხოვნა (მაქს. 5 წუთში). გთხოვთ სცადოთ ცოტა მოგვიანებით.",
        )

    # Honeypot anti-spam trap: silently acknowledge bots without storing or notifying.
    if payload.website.strip():
        return JSONResponse(status_code=200, content={"ok": True, "lead_id": None})

    lead_data = payload.model_dump(exclude={"website"})
    lead_data["client_ip"] = client_ip
    saved = save_lead(lead_data, db_path=LEADS_DB_PATH)
    send_telegram_notification(saved)
    channel_label = CONTACT_CHANNEL_LABELS[saved["contact_channel"]]
    return {
        "ok": True,
        "id": saved["id"],
        "lead_id": saved["id"],
        "contact_channel": saved["contact_channel"],
        "message": f"მოთხოვნა მიღებულია — დაგიკავშირდებით არჩეული არხით ({channel_label}).",
    }


@app.post("/api/events", status_code=201)
def record_event(payload: EventPayload, request: Request) -> dict[str, Any]:
    """Record an allowlisted funnel analytics event (lightweight, rate-limited)."""
    client_ip = _get_client_ip(request)
    if not events_rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=429,
            detail="ანალიტიკის მოთხოვნების ლიმიტი ამოიწურა.",
        )
    event_id = save_analytics_event(
        event_name=payload.event_name,
        source=payload.source,
        referrer=payload.referrer,
        meta=payload.meta,
        session_id=payload.session_id,
        db_path=LEADS_DB_PATH,
    )
    return {"ok": True, "id": event_id}


@app.get("/api/admin/leads")
def get_admin_leads(
    limit: int = 100,
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> dict[str, Any]:
    """Return captured leads protected by ``X-Admin-Key`` against ``ADMIN_API_KEY``."""
    _verify_admin_key(x_admin_key)
    leads = list_leads(limit=limit, db_path=LEADS_DB_PATH)
    return {"count": len(leads), "leads": leads}


@app.get("/api/admin/stats")
def get_admin_stats(
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> dict[str, Any]:
    """Return 7-day and all-time funnel analytics protected by ``X-Admin-Key``."""
    _verify_admin_key(x_admin_key)
    return get_analytics_stats(db_path=LEADS_DB_PATH)
