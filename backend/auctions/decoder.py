"""Copart/IAAI auction URL parser, 3-layer smart enrichment, and NHTSA VIN decoder."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.market.comparison import find_catalog_entry, find_market_price_range

NHTSA_DECODE_URL = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json"
COPART_LOT_DETAILS_URL = "https://www.copart.com/public/data/lotdetails/solr/{lot_id}"
ALLOWED_AUCTION_HOSTS: frozenset[str] = frozenset(
    {"copart.com", "www.copart.com", "m.copart.com", "iaai.com", "www.iaai.com"}
)
DEFAULT_VIN_TIMEOUT_SECONDS = 6.0
DEFAULT_COPART_TIMEOUT_SECONDS = 4.0

_STANDARD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}

_VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
_VIN_SEARCH_PATTERN = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b")
_URL_SEARCH_PATTERN = re.compile(
    r"(https?://[^\s]*?(?:copart|iaai)\.com[^\s]*|(?:www\.|m\.)?(?:copart|iaai)\.com/[^\s]+)",
    re.IGNORECASE,
)
_YEAR_PATTERN = re.compile(r"^(19[89]\d|20[0-3]\d)$")
_ENGINE_LITERS_PATTERN = re.compile(r"(\d\.\d)\s*L\b", re.IGNORECASE)

_US_STATE_CODES: frozenset[str] = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL",
        "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME",
        "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH",
        "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI",
        "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    }
)

_CA_PROVINCE_CODES: frozenset[str] = frozenset(
    {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
)
_LOCATION_REGION_CODES: frozenset[str] = _US_STATE_CODES | _CA_PROVINCE_CODES
_TRIM_CASE_MAP: dict[str, str] = {
    "xdrive": "xDrive",
    "sdrive": "sDrive",
    "xdrive28i": "xDrive28i",
    "xdrive30i": "xDrive30i",
    "xdrive35i": "xDrive35i",
    "xdrive40i": "xDrive40i",
    "xdrive50i": "xDrive50i",
    "sdrive28i": "sDrive28i",
    "sdrive30i": "sDrive30i",
    "awd": "AWD",
    "fwd": "FWD",
    "rwd": "RWD",
    "4wd": "4WD",
    "gt": "GT",
    "se": "SE",
    "le": "LE",
    "xle": "XLE",
    "xse": "XSE",
    "ex": "EX",
    "lx": "LX",
}


def _format_model_token(token: str) -> str:
    low = token.lower()
    if low in _TRIM_CASE_MAP:
        return _TRIM_CASE_MAP[low]
    if low.startswith("xdrive") and len(low) > 6:
        return "xDrive" + low[6:]
    if low.startswith("sdrive") and len(low) > 6:
        return "sDrive" + low[6:]
    if len(token) <= 3 and any(ch.isdigit() for ch in token):
        return token.upper()
    return token.capitalize()


def _clean_model_location_suffix(raw_model: str | None) -> str | None:
    """Strip trailing US state / Canadian province + city tokens from Copart model strings."""
    if not raw_model or not str(raw_model).strip():
        return None
    tokens = [t for t in str(raw_model).strip().split() if t]
    for idx in range(len(tokens) - 1, 0, -1):
        cand = re.sub(r"[^A-Za-z]", "", tokens[idx]).upper()
        if len(cand) == 2 and cand in _LOCATION_REGION_CODES:
            tokens = tokens[:idx]
            break
    cleaned = " ".join(_format_model_token(t) for t in tokens if t).strip()
    return cleaned or None


_ACRONYM_MAKES: dict[str, str] = {
    "bmw": "BMW",
    "gmc": "GMC",
    "ram": "RAM",
    "mini": "MINI",
    "vw": "VW",
    "mercedes-benz": "Mercedes-Benz",
    "mercedes": "Mercedes-Benz",
    "land-rover": "Land Rover",
    "alfa-romeo": "Alfa Romeo",
}

_STOP_SLUG_TOKENS: frozenset[str] = frozenset(
    {
        "clean", "title", "salvage", "certificate", "non", "repairable",
        "cert", "bill", "of", "sale", "rebuilt", "junk", "mv907a", "run",
        "drive", "enhanced", "vehicles", "lot",
    }
)

# Order matters: check severe damage before medium and light.
_DAMAGE_RULES: tuple[tuple[str, int, tuple[str, ...], str], ...] = (
    (
        "severe",
        3500,
        (
            "rollover",
            "water/flood",
            "flood",
            "water damage",
            "burn",
            "fire",
            "all over",
            "biohazard",
            "frame damage",
            "undercarriage",
        ),
        "მძიმე დაზიანება ({label}) — რეკომენდებულია $3,500+ სარეზერვო რემონტის გათვალისწინება და ფარული რისკების შემოწმება.",
    ),
    (
        "medium",
        1800,
        (
            "front end",
            "rear end",
            "right side",
            "left side",
            "side",
            "front",
            "rear",
            "mechanical",
        ),
        "საშუალო დაზიანება ({label}) — სავარაუდო საწყისი რემონტი ~$1,800 (ზუსტი ფასი დამოკიდებულია ფარულ დაზიანებაზე).",
    ),
    (
        "light",
        800,
        (
            "minor dent/scratches",
            "minor dent/scratch",
            "minor dents/scratches",
            "minor dent",
            "scratch",
            "normal wear",
            "hail",
            "vandalism",
        ),
        "მსუბუქი დაზიანება ({label}) — სავარაუდო კოსმეტიკური რემონტი ~$800.",
    ),
)


@dataclass(frozen=True)
class ParsedAuctionUrl:
    """Structured metadata extracted from a Copart or IAAI lot URL."""

    raw_url: str
    auction: str
    lot_id: str | None = None
    year: int | None = None
    make: str | None = None
    model: str | None = None
    state: str | None = None
    title_type: str | None = None  # "salvage" | "clean" | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize parsed URL metadata into a plain dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class DecodedVin:
    """Vehicle specification decoded from NHTSA vPIC API."""

    ok: bool
    vin: str
    make: str | None = None
    model: str | None = None
    year: int | None = None
    engine_cc: int | None = None
    fuel_type: str | None = None  # "petrol" | "diesel" | "hybrid" | "electric" | None
    vehicle_size: str | None = None  # "sedan" | "suv" | "pickup" | None
    body_class: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize decoded VIN information into a plain dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class DamageAssessment:
    """Suggested repair estimate and warning derived from damage keywords."""

    severity: str  # "light" | "medium" | "severe"
    label: str
    suggested_repair_usd: int
    warning: str


def normalize_vin(text: str) -> str:
    """Normalize a VIN candidate string (strip whitespace and uppercase)."""
    return text.strip().upper()


def is_vin(text: str) -> bool:
    """Return True if ``text`` matches the standard 17-character ISO 3779 VIN format."""
    if not isinstance(text, str):
        return False
    return bool(_VIN_PATTERN.match(normalize_vin(text)))


def extract_vin_from_text(text: str) -> str | None:
    """Find and return the first 17-character ISO 3779 VIN embedded in free text."""
    if not isinstance(text, str) or not text.strip():
        return None
    match = _VIN_SEARCH_PATTERN.search(text.upper())
    return match.group(1) if match else None


def extract_auction_url_from_text(text: str) -> str | None:
    """Find and return the first Copart or IAAI URL embedded in free text."""
    if not isinstance(text, str) or not text.strip():
        return None
    match = _URL_SEARCH_PATTERN.search(text)
    if not match:
        return None
    return match.group(1).rstrip(".,);]")


def estimate_repair_from_damage(text: str | None) -> DamageAssessment | None:
    """Map Copart/IAAI damage terms to an indicative repair cost and warning."""
    if not text or not isinstance(text, str):
        return None
    lower = text.lower()
    for severity, amount, keywords, template in _DAMAGE_RULES:
        for kw in keywords:
            if kw in lower:
                label = kw.title()
                return DamageAssessment(
                    severity=severity,
                    label=label,
                    suggested_repair_usd=amount,
                    warning=template.format(label=label),
                )
    return None


def _format_make(raw: str) -> str:
    cleaned = raw.strip()
    lower = cleaned.lower()
    if lower in _ACRONYM_MAKES:
        return _ACRONYM_MAKES[lower]
    return " ".join(
        part.capitalize() if not part.isupper() or len(part) > 3 else part
        for part in cleaned.split()
    )


def _format_slug_make(token: str) -> str:
    lower = token.lower()
    if lower in _ACRONYM_MAKES:
        return _ACRONYM_MAKES[lower]
    return token.capitalize()


def _parse_slug_details(slug: str) -> dict[str, Any]:
    """Extract title type, year, make, model, and state from a URL slug."""
    tokens = [t for t in re.split(r"[^a-zA-Z0-9]+", slug.lower()) if t]
    result: dict[str, Any] = {
        "year": None,
        "make": None,
        "model": None,
        "state": None,
        "title_type": None,
    }
    if not tokens:
        return result

    if "clean" in tokens and "salvage" not in tokens:
        result["title_type"] = "clean"
    elif "salvage" in tokens:
        result["title_type"] = "salvage"

    year_idx: int | None = None
    for idx, token in enumerate(tokens):
        if _YEAR_PATTERN.match(token):
            result["year"] = int(token)
            year_idx = idx
            break

    if year_idx is None:
        return result

    after_year = tokens[year_idx + 1 :]
    if not after_year:
        return result

    state_idx: int | None = None
    for idx in range(len(after_year) - 1, 0, -1):
        candidate = after_year[idx].upper()
        if candidate in _LOCATION_REGION_CODES:
            state_idx = idx
            result["state"] = candidate if candidate in _US_STATE_CODES else None
            break

    vehicle_tokens = after_year[:state_idx] if state_idx is not None else after_year
    vehicle_tokens = [t for t in vehicle_tokens if t not in _STOP_SLUG_TOKENS]

    if vehicle_tokens:
        if len(vehicle_tokens) >= 2 and f"{vehicle_tokens[0]}-{vehicle_tokens[1]}" in _ACRONYM_MAKES:
            result["make"] = _ACRONYM_MAKES[f"{vehicle_tokens[0]}-{vehicle_tokens[1]}"]
            model_tokens = vehicle_tokens[2:]
        else:
            result["make"] = _format_slug_make(vehicle_tokens[0])
            model_tokens = vehicle_tokens[1:]

        if model_tokens:
            result["model"] = _clean_model_location_suffix(" ".join(model_tokens))

    return result


def validate_allowed_auction_url(url: str) -> tuple[str, str]:
    """Validate an auction URL strictly against the SSRF allowlist.

    Only ``https`` (or bare domain upgraded to ``https``) pointing to exact
    allowlisted hosts (``copart.com``, ``www.copart.com``, ``iaai.com``,
    ``www.iaai.com``) is accepted. Localhost, private IPs, and other domains
    are strictly rejected.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("აუქციონის ბმული ცარიელია.")

    raw_url = url.strip()
    if "://" in raw_url:
        parsed_raw = urlparse(raw_url)
        if parsed_raw.scheme.lower() not in ("https", "http"):
            raise ValueError("დაშვებულია მხოლოდ HTTPS ბმულები Copart/IAAI-დან.")
        candidate = raw_url if parsed_raw.scheme.lower() == "https" else f"https://{parsed_raw.netloc}{parsed_raw.path}"
    else:
        candidate = f"https://{raw_url}"

    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise ValueError("ბმულის დომენი არასწორია.")

    if host in ("localhost", "localhost.localdomain"):
        raise ValueError("შიდა/localhost მისამართები დაბლოკილია.")
    try:
        ipaddress.ip_address(host)
        raise ValueError("IP მისამართები დაბლოკილია უსაფრთხოების მიზნით.")
    except ValueError as exc:
        if "დაბლოკილია" in str(exc):
            raise

    if host not in ALLOWED_AUCTION_HOSTS:
        raise ValueError(
            "მხარდაჭერილია მხოლოდ ოფიციალური Copart (copart.com) და IAAI (iaai.com) HTTPS ბმულები."
        )

    auction = "copart" if host.endswith("copart.com") else "iaai"
    return auction, candidate


def parse_auction_url(url: str) -> ParsedAuctionUrl:
    """Parse a Copart or IAAI lot URL into structured auction fields."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("აუქციონის ბმული ცარიელია.")

    raw_url = url.strip()
    auction, safe_url = validate_allowed_auction_url(raw_url)
    parsed = urlparse(safe_url)

    path = parsed.path or ""
    lot_id: str | None = None
    slug = ""

    if auction == "copart":
        match = re.search(r"/lot/(\d+)(?:/([^/?#]+))?", path, re.IGNORECASE)
        if match:
            lot_id = match.group(1)
            slug = match.group(2) or ""
    else:
        match = re.search(
            r"/(?:VehicleDetail|vehicledetails)/(\d+)(?:~[A-Za-z]+|[-/]([^/?#]+))?",
            path,
            re.IGNORECASE,
        )
        if match:
            lot_id = match.group(1)
            slug = match.group(2) or ""

    slug_data = _parse_slug_details(slug) if slug else {}

    return ParsedAuctionUrl(
        raw_url=raw_url,
        auction=auction,
        lot_id=lot_id,
        year=slug_data.get("year"),
        make=slug_data.get("make"),
        model=slug_data.get("model"),
        state=slug_data.get("state"),
        title_type=slug_data.get("title_type"),
    )


def _extract_engine_cc_from_text(engine_text: str | None) -> int | None:
    if not engine_text:
        return None
    match = _ENGINE_LITERS_PATTERN.search(engine_text)
    if not match:
        return None
    try:
        return int(round(float(match.group(1)) * 1000 / 10) * 10)
    except ValueError:
        return None


def _map_copart_fuel(raw_fuel: str | None) -> str | None:
    if not raw_fuel:
        return None
    lower = raw_fuel.strip().lower()
    if "electric" in lower and "hybrid" not in lower:
        return "electric"
    if "hybrid" in lower or "plug-in" in lower or "phev" in lower:
        return "hybrid"
    if "diesel" in lower:
        return "diesel"
    if any(tok in lower for tok in ("gas", "petrol", "flex", "e85")):
        return "petrol"
    return None


def _extract_state_code(raw_state: str | None, yard_name: str | None = None) -> str | None:
    for source in (raw_state, yard_name):
        if not source:
            continue
        match = re.match(r"^\s*([A-Za-z]{2})(?:\b|\s*-)", source)
        if match:
            code = match.group(1).upper()
            if code in _US_STATE_CODES:
                return code
    return None


_ALLOWED_PHOTO_HOSTS: frozenset[str] = frozenset(
    {
        "cs.copart.com",
        "vis.iaai.com",
        "copart.com",
        "www.copart.com",
        "iaai.com",
        "www.iaai.com",
    }
)


def validate_allowed_photo_url(raw_url: str) -> str:
    """Validate that a lot photo URL is HTTPS and targets an allowlisted auction CDN host."""
    url = (raw_url or "").strip()
    if url.startswith("//"):
        url = f"https:{url}"
    if not url:
        raise ValueError("ფოტოს ბმული ცარიელია.")
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        raise ValueError("დაშვებულია მხოლოდ HTTPS ფოტოს ბმული.")
    if parsed.username or parsed.password:
        raise ValueError("არავალიდური ფოტოს ბმული.")
    if not host or host not in _ALLOWED_PHOTO_HOSTS:
        raise ValueError("არანებადართული ფოტოს დომენი (SSRF დაცვა).")
    return url


def _extract_copart_photo_urls(details: dict[str, Any], *, limit: int = 4) -> list[str]:
    """Extract up to ``limit`` allowlisted HTTPS image URLs from Copart lot JSON."""
    candidates: list[str] = []

    sources = [details]
    dyn = details.get("dynamicLotDetails")
    if isinstance(dyn, dict):
        sources.append(dyn)

    for src in sources:
        for single_key in ("tims", "imageUrl", "fullImageUrl", "thb"):
            raw_single = src.get(single_key)
            if isinstance(raw_single, str) and raw_single.strip():
                candidates.append(raw_single.strip())

        for key in ("lotImages", "lot_images", "imageUrls", "images", "la_images"):
            val = src.get(key)
            if not isinstance(val, list):
                continue
            for item in val:
                if isinstance(item, str) and item.strip():
                    candidates.append(item.strip())
                elif isinstance(item, dict):
                    for sub_key in ("url", "fullUrl", "highResUrl", "hdUrl", "thumbnailUrl"):
                        sub = item.get(sub_key)
                        if isinstance(sub, str) and sub.strip():
                            candidates.append(sub.strip())
                            break
                    raw_link = item.get("link")
                    if isinstance(raw_link, str) and raw_link.strip():
                        candidates.append(raw_link.strip())
                    elif isinstance(raw_link, list):
                        for lnk in raw_link:
                            if isinstance(lnk, dict) and isinstance(lnk.get("url"), str) and lnk["url"].strip():
                                candidates.append(lnk["url"].strip())
                                break

    allowed: list[str] = []
    seen: set[str] = set()
    for url in candidates:
        try:
            safe_url = validate_allowed_photo_url(url)
        except ValueError:
            continue
        if safe_url in seen:
            continue
        seen.add(safe_url)
        allowed.append(safe_url)
        if len(allowed) >= limit:
            break
    return allowed


def fetch_copart_lot_details(
    lot_id: str,
    *,
    timeout: float = DEFAULT_COPART_TIMEOUT_SECONDS,
    client: httpx.Client | None = None,
) -> dict[str, Any] | None:
    """Attempt to read public Copart lot details JSON; return ``None`` if unavailable."""
    if not lot_id or not lot_id.isdigit():
        return None

    url = COPART_LOT_DETAILS_URL.format(lot_id=lot_id)
    validate_allowed_auction_url(url)
    try:
        if client is not None:
            response = client.get(url, timeout=timeout, headers=_STANDARD_HEADERS)
        else:
            with httpx.Client(timeout=timeout, headers=_STANDARD_HEADERS) as http_client:
                response = http_client.get(url)
        if response.status_code != 200:
            return None
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None

    if not isinstance(payload, dict):
        return None
    details = (payload.get("data") or {}).get("lotDetails")
    if not isinstance(details, dict):
        return None

    vin_raw = str(details.get("fv") or details.get("vin") or "").strip().upper()
    vin = vin_raw if is_vin(vin_raw) else None

    # Never treat Copart Estimated Retail Value ("la" / "erv" / "retailValue") as a bid.
    bid_val: float | None = None
    for key in ("hb", "currentBid", "highBid", "buyNowPrice", "buyItNowPrice", "bnp"):
        raw = details.get(key)
        if raw is not None:
            try:
                num = float(raw)
                if num > 0:
                    bid_val = round(num, 2)
                    break
            except (TypeError, ValueError):
                continue

    erv_val: float | None = None
    for key in ("la", "erv", "retailValue", "estimatedRetailValue"):
        raw = details.get(key)
        if raw is not None:
            try:
                num = float(raw)
                if num > 0:
                    erv_val = round(num, 2)
                    break
            except (TypeError, ValueError):
                continue

    year: int | None = None
    raw_year = details.get("lcy") or details.get("year")
    if raw_year is not None:
        try:
            y = int(raw_year)
            if 1900 <= y <= 2100:
                year = y
        except (TypeError, ValueError):
            pass

    raw_make = str(details.get("mkn") or details.get("make") or "").strip()
    raw_model = str(details.get("lm") or details.get("lmd") or details.get("model") or "").strip()
    raw_engine = str(details.get("egn") or details.get("engine") or "").strip()
    raw_fuel = str(details.get("ft") or details.get("fuel") or "").strip()
    fuel_type = _map_copart_fuel(raw_fuel)
    engine_cc = 0 if fuel_type == "electric" else _extract_engine_cc_from_text(raw_engine)
    state_code = _extract_state_code(
        str(details.get("locState") or details.get("st") or ""),
        str(details.get("yn") or ""),
    )

    primary_damage = str(details.get("dd") or details.get("primaryDamage") or "").strip() or None
    raw_title = str(details.get("td") or details.get("ts") or details.get("titleType") or "").lower()
    title_type: str | None = None
    if "clean" in raw_title and "salvage" not in raw_title:
        title_type = "clean"
    elif "salvage" in raw_title:
        title_type = "salvage"

    return {
        "vin": vin,
        "hammer_price_usd": bid_val,
        "estimated_retail_usd": erv_val,
        "year": year,
        "make": _format_make(raw_make) if raw_make else None,
        "model": _clean_model_location_suffix(raw_model),
        "engine_cc": engine_cc,
        "fuel_type": fuel_type,
        "state": state_code,
        "primary_damage": primary_damage,
        "title_type": title_type,
        "photo_urls": _extract_copart_photo_urls(details),
    }


def _extract_engine_cc(row: dict[str, Any], fuel_type: str | None) -> int | None:
    if fuel_type == "electric":
        return 0

    cc_raw = str(row.get("DisplacementCC") or "").strip()
    if cc_raw:
        try:
            cc_val = int(round(float(cc_raw)))
            if cc_val > 0:
                return cc_val
        except ValueError:
            pass

    l_raw = str(row.get("DisplacementL") or "").strip()
    if l_raw:
        try:
            l_val = float(l_raw)
            if l_val > 0:
                return int(round(l_val * 1000 / 10) * 10)
        except ValueError:
            pass

    return None


def _map_fuel_type(row: dict[str, Any]) -> str | None:
    electrification = str(row.get("ElectrificationLevel") or "").lower()
    primary = str(row.get("FuelTypePrimary") or "").lower()
    secondary = str(row.get("FuelTypeSecondary") or "").lower()

    if "bev" in electrification or "battery electric" in electrification:
        return "electric"
    if primary == "electric" and not secondary:
        return "electric"

    if (
        "hev" in electrification
        or "phev" in electrification
        or "hybrid" in electrification
        or "hybrid" in primary
        or "hybrid" in secondary
        or ("electric" in secondary and any(x in primary for x in ("gasoline", "petrol", "diesel")))
        or ("electric" in primary and any(x in secondary for x in ("gasoline", "petrol", "diesel")))
    ):
        return "hybrid"

    if "diesel" in primary:
        return "diesel"
    if any(x in primary for x in ("gasoline", "petrol", "flex", "ethanol", "e85")):
        return "petrol"
    if "electric" in primary:
        return "electric"

    return None


def _map_vehicle_size(body_class: str, vehicle_type: str) -> str | None:
    text = f"{body_class} {vehicle_type}".lower()
    if not text.strip():
        return None
    if any(x in text for x in ("pickup", "truck")):
        return "pickup"
    if any(x in text for x in ("suv", "sport utility", "multipurpose", "crossover", "mpv", "minivan", "van")):
        return "suv"
    if any(x in text for x in ("sedan", "coupe", "hatchback", "convertible", "wagon", "saloon", "liftback", "passenger car")):
        return "sedan"
    return "sedan"


def decode_vin(
    vin: str,
    *,
    timeout: float = DEFAULT_VIN_TIMEOUT_SECONDS,
    client: httpx.Client | None = None,
) -> DecodedVin:
    """Decode a 17-character VIN using the free NHTSA vPIC API."""
    cleaned_vin = normalize_vin(vin or "")
    if not is_vin(cleaned_vin):
        return DecodedVin(
            ok=False,
            vin=cleaned_vin,
            error="არასწორი VIN კოდი. VIN უნდა შეიცავდეს ზუსტად 17 სიმბოლოს (I, O, Q-ის გარეშე).",
        )

    url = NHTSA_DECODE_URL.format(vin=cleaned_vin)

    try:
        if client is not None:
            response = client.get(url, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout) as http_client:
                response = http_client.get(url)
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException:
        return DecodedVin(
            ok=False,
            vin=cleaned_vin,
            error="NHTSA სერვისის პასუხს დრო ამოეწურა (timeout). სცადეთ მოგვიანებით.",
        )
    except httpx.HTTPError:
        return DecodedVin(
            ok=False,
            vin=cleaned_vin,
            error="NHTSA სერვისთან დაკავშირება ვერ მოხერხდა.",
        )
    except ValueError:
        return DecodedVin(
            ok=False,
            vin=cleaned_vin,
            error="NHTSA სერვისიდან მიღებულია არასწორი პასუხი.",
        )

    results = payload.get("Results") if isinstance(payload, dict) else None
    if not results or not isinstance(results, list):
        return DecodedVin(
            ok=False,
            vin=cleaned_vin,
            error="VIN კოდზე მონაცემები ვერ მოიძებნა.",
        )

    row = results[0]
    raw_make = str(row.get("Make") or "").strip()
    raw_model = str(row.get("Model") or "").strip()
    raw_year = str(row.get("ModelYear") or "").strip()
    body_class = str(row.get("BodyClass") or "").strip() or None
    vehicle_type = str(row.get("VehicleType") or "").strip()

    year: int | None = None
    if raw_year.isdigit():
        parsed_year = int(raw_year)
        if 1900 <= parsed_year <= 2100:
            year = parsed_year

    if not raw_make and not raw_model:
        error_text = str(row.get("ErrorText") or "").strip()
        return DecodedVin(
            ok=False,
            vin=cleaned_vin,
            error=error_text or "VIN კოდის ამოცნობა ვერ მოხერხდა.",
        )

    fuel_type = _map_fuel_type(row)
    engine_cc = _extract_engine_cc(row, fuel_type)
    vehicle_size = _map_vehicle_size(body_class or "", vehicle_type)

    return DecodedVin(
        ok=True,
        vin=cleaned_vin,
        make=_format_make(raw_make) if raw_make else None,
        model=raw_model or None,
        year=year,
        engine_cc=engine_cc,
        fuel_type=fuel_type,
        vehicle_size=vehicle_size,
        body_class=body_class,
        error=None,
    )


def smart_analyze_input(
    input_text: str,
    *,
    copart_client: httpx.Client | None = None,
    vin_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """3-layer smart extractor for Copart/IAAI URLs, VINs, and pasted lot text."""
    text = (input_text or "").strip()
    if not text:
        raise ValueError("შეიყვანეთ 17-სიმბოლოიანი VIN კოდი ან Copart/IAAI ბმული.")

    url_candidate = extract_auction_url_from_text(text)
    embedded_vin = extract_vin_from_text(text)
    text_damage = estimate_repair_from_damage(text)

    if url_candidate:
        parsed = parse_auction_url(url_candidate)
        fields: dict[str, Any] = parsed.to_dict()
        hints: list[str] = []
        source_layer = "url_only"
        damage_warning: str | None = None

        # Layer 1: Copart public lot JSON (best-effort; never raises on 403/timeout)
        copart_live: dict[str, Any] | None = None
        if parsed.auction == "copart" and parsed.lot_id:
            copart_live = fetch_copart_lot_details(parsed.lot_id, client=copart_client)
            if copart_live is not None:
                source_layer = "copart_live"
                for key, val in copart_live.items():
                    if val is not None and (fields.get(key) is None or key in ("make", "model", "title_type")):
                        fields[key] = val
                hints.append("Copart-ის ლოტიდან მონაცემები ავტომატურად ჩაიტვირთა.")

        # If a VIN was found in Copart JSON or pasted text, enrich technical fields via NHTSA.
        resolved_vin = fields.get("vin") or embedded_vin
        if resolved_vin:
            fields["vin"] = resolved_vin
            vin_info = decode_vin(resolved_vin, client=vin_client)
            if vin_info.ok:
                for key in ("make", "model", "year", "engine_cc", "fuel_type", "vehicle_size"):
                    val = getattr(vin_info, key)
                    if val is not None and fields.get(key) is None:
                        fields[key] = val
                hints.append("ტექნიკური მონაცემები შეივსო NHTSA VIN ბაზიდან.")

        # Layer 2: Graceful catalog fallback when Copart data wasn't available or specs are missing.
        catalog_used = False
        entry = find_catalog_entry(fields.get("make"), fields.get("model"))
        if entry is not None:
            if fields.get("engine_cc") is None:
                fields["engine_cc"] = entry["default_engine_cc"]
                catalog_used = True
            if fields.get("fuel_type") is None:
                fields["fuel_type"] = entry["default_fuel_type"]
                catalog_used = True
            if fields.get("vehicle_size") is None:
                fields["vehicle_size"] = entry["default_vehicle_size"]
                catalog_used = True

            price_match = find_market_price_range(
                fields.get("make"), fields.get("model"), fields.get("year")
            )
            if price_match is not None:
                fields["market_price_usd"] = float(price_match[1]["median_usd"])
                catalog_used = True

        if parsed.auction == "copart" and parsed.lot_id and copart_live is None:
            source_layer = "catalog_fallback" if catalog_used else "url_only"
            hints.append(
                "Copart-ის პირდაპირი მონაცემები ამჯერად მიუწვდომელია — ველები შეივსო ლინკიდან"
                + (" და მოდელის კატალოგიდან." if catalog_used else ".")
            )
        elif parsed.auction == "iaai" and catalog_used:
            source_layer = "catalog_fallback"
            hints.append("IAAI ლინკის მონაცემები გამდიდრდა მოდელის კატალოგიდან.")

        # Layer 3: Damage keyword -> suggested repair estimate & warning.
        damage_source = fields.get("primary_damage") or text
        assessment = estimate_repair_from_damage(damage_source) or text_damage
        if assessment is not None:
            fields["primary_damage"] = fields.get("primary_damage") or assessment.label
            fields["repair_mid_usd"] = assessment.suggested_repair_usd
            fields["damage_severity"] = assessment.severity
            damage_warning = assessment.warning
            hints.append(f"დაზიანების მიხედვით შემოთავაზებულია რემონტი: ${assessment.suggested_repair_usd:,}.")

        if fields.get("hammer_price_usd") is None:
            hints.append("გთხოვთ დააზუსტოთ აუქციონის მიმდინარე ფსონი ($).")

        photo_urls = fields.pop("photo_urls", []) if isinstance(fields.get("photo_urls"), list) else []
        image_urls = photo_urls[:3]

        return {
            "input_type": "url",
            "ok": True,
            "source_layer": source_layer,
            "fields": fields,
            "image_url": image_urls[0] if image_urls else None,
            "image_urls": image_urls,
            "photo_urls": photo_urls,
            "hints": hints,
            "damage_warning": damage_warning,
            "error": None,
        }

    if is_vin(text) or embedded_vin:
        target_vin = normalize_vin(text) if is_vin(text) else embedded_vin
        assert target_vin is not None
        decoded = decode_vin(target_vin, client=vin_client)
        fields = decoded.to_dict()
        hints = []
        damage_warning = None

        if text_damage is not None:
            fields["primary_damage"] = text_damage.label
            fields["repair_mid_usd"] = text_damage.suggested_repair_usd
            fields["damage_severity"] = text_damage.severity
            damage_warning = text_damage.warning
            hints.append(f"დაზიანების მიხედვით შემოთავაზებულია რემონტი: ${text_damage.suggested_repair_usd:,}.")

        return {
            "input_type": "vin",
            "ok": decoded.ok,
            "source_layer": "nhtsa_vin",
            "fields": fields,
            "hints": hints,
            "damage_warning": damage_warning,
            "error": decoded.error,
        }

    if text_damage is not None:
        return {
            "input_type": "damage",
            "ok": True,
            "source_layer": "text_damage",
            "fields": {
                "primary_damage": text_damage.label,
                "repair_mid_usd": text_damage.suggested_repair_usd,
                "damage_severity": text_damage.severity,
            },
            "hints": [f"დაზიანების მიხედვით შემოთავაზებულია რემონტი: ${text_damage.suggested_repair_usd:,}."],
            "damage_warning": text_damage.warning,
            "error": None,
        }

    raise ValueError(
        "ტექსტი ვერ ამოვიცანით. შეიყვანეთ 17-სიმბოლოიანი VIN კოდი, Copart/IAAI-ის ბმული "
        "ან მანქანის მოდელი (მაგ. ქემრი 2021, BMW X5)."
    )
