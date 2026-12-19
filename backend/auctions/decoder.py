"""Copart/IAAI auction URL parser and NHTSA vPIC VIN decoder."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

NHTSA_DECODE_URL = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json"
DEFAULT_VIN_TIMEOUT_SECONDS = 6.0

_VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
_YEAR_PATTERN = re.compile(r"^(19[89]\d|20[0-3]\d)$")

_US_STATE_CODES: frozenset[str] = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL",
        "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME",
        "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH",
        "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI",
        "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    }
)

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


def normalize_vin(text: str) -> str:
    """Normalize a VIN candidate string (strip whitespace and uppercase)."""
    return text.strip().upper()


def is_vin(text: str) -> bool:
    """Return True if ``text`` matches the standard 17-character ISO 3779 VIN format."""
    if not isinstance(text, str):
        return False
    return bool(_VIN_PATTERN.match(normalize_vin(text)))


def _format_make(raw: str) -> str:
    cleaned = raw.strip()
    lower = cleaned.lower()
    if lower in _ACRONYM_MAKES:
        return _ACRONYM_MAKES[lower]
    return " ".join(part.capitalize() if not part.isupper() or len(part) > 3 else part for part in cleaned.split())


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

    # Locate the US state token (usually right before the city/yard name).
    state_idx: int | None = None
    for idx in range(len(after_year) - 1, 0, -1):
        candidate = after_year[idx].upper()
        if candidate in _US_STATE_CODES:
            state_idx = idx
            result["state"] = candidate
            break

    vehicle_tokens = after_year[:state_idx] if state_idx is not None else after_year
    vehicle_tokens = [t for t in vehicle_tokens if t not in _STOP_SLUG_TOKENS]

    if vehicle_tokens:
        # Handle two-word makes like "land rover" or "mercedes benz".
        if len(vehicle_tokens) >= 2 and f"{vehicle_tokens[0]}-{vehicle_tokens[1]}" in _ACRONYM_MAKES:
            result["make"] = _ACRONYM_MAKES[f"{vehicle_tokens[0]}-{vehicle_tokens[1]}"]
            model_tokens = vehicle_tokens[2:]
        else:
            result["make"] = _format_slug_make(vehicle_tokens[0])
            model_tokens = vehicle_tokens[1:]

        if model_tokens:
            result["model"] = " ".join(
                t.upper() if len(t) <= 3 and any(ch.isdigit() for ch in t) else t.capitalize()
                for t in model_tokens
            )

    return result


def parse_auction_url(url: str) -> ParsedAuctionUrl:
    """Parse a Copart or IAAI lot URL into structured auction fields.

    Raises:
        ValueError: If ``url`` is empty or not a supported Copart/IAAI URL.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("აუქციონის ბმული ცარიელია.")

    raw_url = url.strip()
    candidate = raw_url if "://" in raw_url else f"https://{raw_url}"
    parsed = urlparse(candidate)
    host = (parsed.netloc or "").lower()

    if host.endswith("copart.com"):
        auction = "copart"
    elif host.endswith("iaai.com"):
        auction = "iaai"
    else:
        raise ValueError(
            "მხარდაჭერილია მხოლოდ Copart (copart.com) და IAAI (iaai.com) ბმულები."
        )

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
