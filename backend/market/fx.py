"""Live USD/GEL exchange rate client backed by the National Bank of Georgia API."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

NBG_USD_URL = "https://nbg.gov.ge/gw/api/ct/monetarypolicy/currencies/ka/json/?currencies=USD"
DEFAULT_FALLBACK_RATE = 2.59
CACHE_TTL_SECONDS = 6 * 3600  # 6 hours
FALLBACK_CACHE_TTL_SECONDS = 5 * 60  # 5 minutes negative cache
DEFAULT_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class ExchangeRateResult:
    """Exchange rate lookup result with source metadata."""

    rate: float
    source: str  # "nbg" | "fallback"
    cached: bool = False
    currency_date: str | None = None
    fetched_at: float | None = None


_cache_lock = threading.Lock()
_cached_rate: ExchangeRateResult | None = None


def clear_fx_cache() -> None:
    """Clear the in-memory NBG exchange rate cache."""
    global _cached_rate
    with _cache_lock:
        _cached_rate = None


def _cache_ttl_for(entry: ExchangeRateResult) -> float:
    return FALLBACK_CACHE_TTL_SECONDS if entry.source == "fallback" else CACHE_TTL_SECONDS


def get_cached_usd_to_gel_rate(*, now: float | None = None) -> ExchangeRateResult | None:
    """Return the in-memory cached NBG rate without making any network call."""
    current_time = time.time() if now is None else now
    with _cache_lock:
        if (
            _cached_rate is not None
            and _cached_rate.fetched_at is not None
            and (current_time - _cached_rate.fetched_at) < _cache_ttl_for(_cached_rate)
        ):
            return ExchangeRateResult(
                rate=_cached_rate.rate,
                source=_cached_rate.source,
                cached=True,
                currency_date=_cached_rate.currency_date,
                fetched_at=_cached_rate.fetched_at,
            )
    return None


def _parse_nbg_payload(payload: Any) -> tuple[float, str | None]:
    if not isinstance(payload, list) or not payload:
        raise ValueError("Unexpected NBG API payload format.")

    entry = payload[0]
    currencies = entry.get("currencies") if isinstance(entry, dict) else None
    if not isinstance(currencies, list) or not currencies:
        raise ValueError("NBG API response missing currencies list.")

    usd_item = next(
        (item for item in currencies if isinstance(item, dict) and item.get("code") == "USD"),
        currencies[0],
    )
    raw_rate = float(usd_item["rate"])
    quantity = float(usd_item.get("quantity") or 1)
    if quantity <= 0:
        raise ValueError("Invalid currency quantity in NBG API response.")

    rate = round(raw_rate / quantity, 4)
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("Invalid USD/GEL rate in NBG API response.")

    currency_date = str(entry.get("date") or "") or None
    return rate, currency_date


def get_usd_to_gel_rate(
    *,
    force_refresh: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    client: httpx.Client | None = None,
    now: float | None = None,
) -> ExchangeRateResult:
    """Fetch USD/GEL exchange rate from NBG with a 6-hour in-memory cache.

    Falls back safely to ``DEFAULT_FALLBACK_RATE`` (2.59) with
    ``source="fallback"`` if the network or API is unavailable.
    """
    global _cached_rate
    current_time = time.time() if now is None else now

    with _cache_lock:
        if (
            not force_refresh
            and _cached_rate is not None
            and _cached_rate.fetched_at is not None
            and (current_time - _cached_rate.fetched_at) < _cache_ttl_for(_cached_rate)
        ):
            return ExchangeRateResult(
                rate=_cached_rate.rate,
                source=_cached_rate.source,
                cached=True,
                currency_date=_cached_rate.currency_date,
                fetched_at=_cached_rate.fetched_at,
            )

    try:
        if client is not None:
            response = client.get(NBG_USD_URL, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout) as http_client:
                response = http_client.get(NBG_USD_URL)
        response.raise_for_status()
        rate, currency_date = _parse_nbg_payload(response.json())
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        fallback_result = ExchangeRateResult(
            rate=DEFAULT_FALLBACK_RATE,
            source="fallback",
            cached=False,
            currency_date=None,
            fetched_at=current_time,
        )
        with _cache_lock:
            _cached_rate = fallback_result
        return fallback_result

    result = ExchangeRateResult(
        rate=rate,
        source="nbg",
        cached=False,
        currency_date=currency_date,
        fetched_at=current_time,
    )
    with _cache_lock:
        _cached_rate = result

    return result
