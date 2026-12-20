"""Official NHTSA vehicle recalls lookup with 24-hour in-memory TTL cache."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

NHTSA_RECALLS_URL = "https://api.nhtsa.gov/recalls/recallsByVehicle"
CACHE_TTL_SECONDS = 24 * 3600  # 24 hours
DEFAULT_TIMEOUT_SECONDS = 3.0

_cache_lock = threading.Lock()
_recalls_cache: dict[tuple[str, str, int], tuple[float, dict[str, Any]]] = {}


def clear_recalls_cache() -> None:
    """Clear the in-memory NHTSA recalls cache."""
    with _cache_lock:
        _recalls_cache.clear()


def _normalize_model_for_nhtsa(model: str) -> str:
    """Strip common trim suffixes (e.g. 'HR-V LX' -> 'HR-V') for NHTSA queries."""
    cleaned = model.strip()
    tokens = cleaned.split()
    if len(tokens) >= 2 and tokens[-1].upper() in {
        "LX", "EX", "EX-L", "SE", "LE", "XLE", "XSE", "SX", "SXT", "LT", "LTZ", "LS",
        "GT", "SR", "SV", "SL", "LIMITED", "SPORT", "TOURING", "BASE", "HYBRID", "AWD", "FWD",
    }:
        return " ".join(tokens[:-1])
    return cleaned


def get_vehicle_recalls(
    make: str,
    model: str,
    year: int,
    *,
    client: httpx.Client | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    now: float | None = None,
) -> dict[str, Any]:
    """Fetch official US NHTSA recalls for ``make`` / ``model`` / ``year``.

    Always returns a graceful JSON-safe dict; never raises on upstream failures.
    """
    clean_make = (make or "").strip()
    clean_model = _normalize_model_for_nhtsa(model or "")
    try:
        clean_year = int(year)
    except (TypeError, ValueError):
        return {
            "available": False,
            "make": clean_make,
            "model": clean_model,
            "year": year,
            "recall_count": 0,
            "top_recalls": [],
            "cached": False,
        }

    if not clean_make or not clean_model or not (1990 <= clean_year <= 2030):
        return {
            "available": False,
            "make": clean_make,
            "model": clean_model,
            "year": clean_year,
            "recall_count": 0,
            "top_recalls": [],
            "cached": False,
        }

    cache_key = (clean_make.lower(), clean_model.lower(), clean_year)
    current_time = time.time() if now is None else now

    with _cache_lock:
        cached_entry = _recalls_cache.get(cache_key)
        if cached_entry is not None and (current_time - cached_entry[0]) < CACHE_TTL_SECONDS:
            return {**cached_entry[1], "cached": True}

    url = (
        f"{NHTSA_RECALLS_URL}?make={quote(clean_make)}"
        f"&model={quote(clean_model)}&modelYear={clean_year}"
    )

    try:
        if client is not None:
            response = client.get(url, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout) as http_client:
                response = http_client.get(url)
        response.raise_for_status()
        payload = response.json()
        raw_results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(raw_results, list):
            raw_results = []
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.warning("NHTSA recalls lookup failed: %s", type(exc).__name__)
        return {
            "available": False,
            "make": clean_make,
            "model": clean_model,
            "year": clean_year,
            "recall_count": 0,
            "top_recalls": [],
            "cached": False,
        }

    top_recalls: list[dict[str, str]] = []
    for row in raw_results[:3]:
        if not isinstance(row, dict):
            continue
        component = str(row.get("Component") or "").strip()[:140]
        summary = str(row.get("Summary") or "").strip()[:240]
        campaign = str(row.get("NHTSACampaignNumber") or "").strip()[:40]
        if not component and not summary:
            continue
        top_recalls.append(
            {
                "component": component or "ზოგადი კომპონენტი",
                "summary": summary,
                "nhtsa_campaign_number": campaign,
            }
        )

    result = {
        "available": True,
        "make": clean_make,
        "model": clean_model,
        "year": clean_year,
        "recall_count": len(raw_results),
        "top_recalls": top_recalls,
        "cached": False,
    }
    with _cache_lock:
        _recalls_cache[cache_key] = (current_time, result)
    return result
