"""Live Georgian market and Copart/IAAI lot search using Gemini Google Search Grounding."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx

from backend.ai.advisor import (
    _get_gemini_config,
    _sanitize_error_text,
    post_gemini_generate_content,
)

logger = logging.getLogger(__name__)

DEFAULT_LIVE_SEARCH_TIMEOUT = 18.0
_GEORGIAN_KEYWORDS = ("myauto", "autospot", "autopapa", "auto.ge", "მანქან", "ავტო")
_COPART_KEYWORDS = ("copart", "iaai")

# Verified MyAuto.ge manufacturer IDs (direct fallback when exact model ID is missing).
MYAUTO_MAN_IDS: dict[str, str] = {
    "acura": "1",
    "audi": "2",
    "bmw": "3",
    "chevrolet": "5",
    "chrysler": "6",
    "dodge": "9",
    "ford": "12",
    "gmc": "13",
    "honda": "14",
    "hyundai": "16",
    "infiniti": "17",
    "jeep": "19",
    "kia": "20",
    "land rover": "21",
    "lexus": "23",
    "mazda": "24",
    "mercedes-benz": "25",
    "mercedes": "25",
    "mini": "26",
    "mitsubishi": "27",
    "nissan": "30",
    "porsche": "33",
    "subaru": "39",
    "suzuki": "40",
    "toyota": "41",
    "volkswagen": "42",
    "vw": "42",
    "volvo": "43",
    "tesla": "224",
}

# Verified MyAuto.ge mansNModels IDs (extend strictly with confirmed IDs).
MYAUTO_MANS_MODELS: dict[tuple[str, str], str] = {
    ("honda", "civic"): "14.348",
    ("honda", "hr-v"): "14.358",
    ("honda", "hrv"): "14.358",
    ("hyundai", "santa fe"): "16.404",
    ("subaru", "outback"): "39.1698",
    ("subaru", "crosstrek"): "39.1925",
    ("toyota", "camry"): "41.1089",
}


def build_copart_search_url(
    make: str | None,
    model: str | None,
    year: int | None = None,
) -> str:
    """Build a direct Copart search URL for a vehicle."""
    terms = " ".join(str(x).strip() for x in (year, make, model) if x)
    if not terms:
        return "https://www.copart.com/lotSearchResults"
    return f"https://www.copart.com/lotSearchResults?free=true&query={quote_plus(terms)}"


def build_myauto_search_url(
    make: str | None,
    model: str | None,
    year: int | None = None,
) -> str:
    """Build a 100% direct MyAuto.ge filtered URL (never Google Search)."""
    norm_make = (make or "").strip().lower()
    norm_model = (model or "").strip().lower()

    target_id = MYAUTO_MANS_MODELS.get((norm_make, norm_model))
    if not target_id and norm_model:
        # Handle trim suffixes (e.g. "HR-V LX" -> "hr-v", "Santa Fe Sport" -> "santa fe")
        for (m_make, m_model), m_id in MYAUTO_MANS_MODELS.items():
            if m_make == norm_make and (norm_model.startswith(m_model) or m_model in norm_model):
                target_id = m_id
                break
    if not target_id:
        target_id = MYAUTO_MAN_IDS.get(norm_make)

    year_params = ""
    if year is not None:
        year_params = f"&yearFrom={year - 1}&yearTo={year + 1}"
    man_param = f"&mansNModels={target_id}" if target_id else ""
    return (
        "https://www.myauto.ge/ka/s/iyideba-manqanebi"
        f"?vehicleType=0&bargainType=0{man_param}{year_params}&currId=1"
    )


def build_direct_search_links(
    make: str | None,
    model: str | None,
    year: int | None = None,
) -> list[dict[str, str]]:
    """Build reliable direct search URLs for Copart and major Georgian marketplaces."""
    terms = " ".join(str(x).strip() for x in (year, make, model) if x)
    copart_url = build_copart_search_url(make, model, year)
    myauto_url = build_myauto_search_url(make, model, year)
    if not terms:
        return [
            {"site": "Copart.com", "url": copart_url},
            {"site": "MyAuto.ge", "url": myauto_url},
            {"site": "Autospot.ge", "url": "https://www.autospot.ge"},
            {"site": "Autopapa.ge", "url": "https://autopapa.ge"},
        ]
    return [
        {"site": "Copart.com", "url": copart_url},
        {"site": "MyAuto.ge", "url": myauto_url},
        {
            "site": "Autospot.ge",
            "url": f"https://www.google.com/search?q={quote_plus('site:autospot.ge ' + terms)}",
        },
        {
            "site": "Autopapa.ge",
            "url": f"https://www.google.com/search?q={quote_plus('site:autopapa.ge ' + terms)}",
        },
    ]


def _resolve_display_domain(url: str, title: str) -> str:
    """Resolve a human-readable site label even for Google grounding-api-redirect URLs."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if "grounding-api-redirect" not in url.lower() and "vertexaisearch.cloud.google.com" not in host:
        return host or "link"

    lower_title = title.lower()
    for label in ("myauto.ge", "autospot.ge", "autopapa.ge", "copart.com", "iaai.com"):
        if label in lower_title or label.split(".")[0] in lower_title:
            return label
    return title.strip() or host or "link"


def _extract_grounding_groups(
    payload: dict[str, Any],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Split real, unique HTTP(S) grounding URLs into Georgian and Copart/IAAI lists.

    Checks BOTH ``web.uri`` and ``web.title`` case-insensitively because Google
    Search Grounding wraps links in ``vertexaisearch.cloud.google.com/grounding-api-redirect/...``
    and places the actual site domain in ``web.title``.
    """
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return [], []

    grounding = candidates[0].get("groundingMetadata") or {}
    chunks = grounding.get("groundingChunks") or []
    if not isinstance(chunks, list):
        return [], []

    seen: set[str] = set()
    georgian: list[dict[str, str]] = []
    copart_lots: list[dict[str, str]] = []
    copart_other: list[dict[str, str]] = []

    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        web = chunk.get("web") or {}
        if not isinstance(web, dict):
            continue
        url = str(web.get("uri") or "").strip()
        if not (url.startswith("https://") or url.startswith("http://")):
            continue
        if url in seen:
            continue
        seen.add(url)

        title = str(web.get("title") or "").strip()
        combined_text = f"{url} {title}".lower()
        domain = _resolve_display_domain(url, title)
        item = {"title": title or domain, "url": url, "domain": domain}

        if any(kw in combined_text for kw in _COPART_KEYWORDS):
            if "/lot/" in url.lower() or "lot" in title.lower():
                copart_lots.append(item)
            else:
                copart_other.append(item)
        elif any(kw in combined_text for kw in _GEORGIAN_KEYWORDS):
            georgian.append(item)

    return georgian[:6], (copart_lots + copart_other)[:6]


def _extract_text_summary(payload: dict[str, Any]) -> str:
    try:
        parts = payload["candidates"][0]["content"]["parts"]
        texts = [str(p.get("text") or "").strip() for p in parts if isinstance(p, dict)]
        return "\n".join(t for t in texts if t).strip()
    except (KeyError, IndexError, TypeError):
        return ""


def search_live_georgian_listings(
    make: str | None,
    model: str | None,
    year: int | None = None,
    *,
    client: httpx.Client | None = None,
    timeout: float = DEFAULT_LIVE_SEARCH_TIMEOUT,
) -> dict[str, Any]:
    """Search real Georgian listings and Copart/IAAI lots via Gemini Google Search Grounding."""
    query = " ".join(str(x).strip() for x in (year, make, model) if x)
    copart_url = build_copart_search_url(make, model, year)
    myauto_url = build_myauto_search_url(make, model, year)
    direct_links = build_direct_search_links(make, model, year)
    api_key, gemini_model = _get_gemini_config()

    if not query:
        return {
            "source": "fallback",
            "query": "",
            "summary_ka": "მიუთითეთ მარკა და მოდელი ძებნისთვის.",
            "georgian_listings": [],
            "copart_listings": [],
            "listings": [],
            "copart_search_url": copart_url,
            "myauto_search_url": myauto_url,
            "direct_search_links": direct_links,
        }

    if not api_key:
        return {
            "source": "fallback",
            "query": query,
            "summary_ka": f"გახსენით {query}-ის პირდაპირი ძებნა Copart-სა და ქართულ საიტებზე:",
            "georgian_listings": [],
            "copart_listings": [],
            "listings": [],
            "copart_search_url": copart_url,
            "myauto_search_url": myauto_url,
            "direct_search_links": direct_links,
        }

    prompt = (
        f"მოძებნე {query} ავტომობილის რეალური განცხადებები ორ წყაროში: "
        "1) საქართველოს ბაზარზე (myauto.ge, autospot.ge, autopapa.ge) და "
        "2) Copart / IAAI-ზე (copart.com, iaai.com). "
        "მოკლედ (2–3 წინადადებით, ქართულად) შეაჯამე ნაპოვნი ფასების რეალური დიაპაზონი USD-ში. "
        "არ მოიგონო ყალბი ლინკები ან ფასები — დაეყრდენი მხოლოდ ძებნის შედეგებს."
    )
    # NOTE: Do NOT set responseMimeType="application/json" when using google_search tool,
    # as Gemini REST API returns HTTP 400 for that combination.
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.2},
    }

    try:
        payload, _ = post_gemini_generate_content(
            body,
            api_key=api_key,
            model=gemini_model,
            timeout=timeout,
            client=client,
        )
        georgian_listings, copart_listings = _extract_grounding_groups(payload)
        combined = georgian_listings + copart_listings
        summary = _extract_text_summary(payload)
        if not summary:
            summary = (
                f"ნაპოვნია {len(georgian_listings)} ქართული და {len(copart_listings)} Copart/IAAI ლინკი {query}-ისთვის."
                if combined
                else f"{query}-ზე კონკრეტული ლინკი ვერ მოიძებნა — გამოიყენეთ პირდაპირი ძებნის ღილაკები."
            )
        return {
            "source": "gemini_grounded",
            "query": query,
            "summary_ka": summary,
            "georgian_listings": georgian_listings,
            "copart_listings": copart_listings,
            "listings": combined,
            "copart_search_url": copart_url,
            "myauto_search_url": myauto_url,
            "direct_search_links": direct_links,
        }
    except httpx.HTTPStatusError as exc:
        err_msg = exc.response.reason_phrase or "HTTP error"
        try:
            err_json = exc.response.json()
            if isinstance(err_json, dict) and isinstance(err_json.get("error"), dict):
                err_msg = str(err_json["error"].get("message") or err_msg)
        except ValueError:
            pass
        logger.warning(
            "Gemini live market search HTTP error: status=%s reason=%s model=%s",
            exc.response.status_code,
            _sanitize_error_text(err_msg, api_key),
            gemini_model,
        )
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning(
            "Gemini live market search failed: %s (model=%s)",
            type(exc).__name__,
            gemini_model,
        )

    return {
        "source": "fallback",
        "query": query,
        "summary_ka": f"ცოცხალი ძებნა ამჯერად მიუწვდომელია — გამოიყენეთ პირდაპირი ლინკები {query}-ისთვის:",
        "georgian_listings": [],
        "copart_listings": [],
        "listings": [],
        "copart_search_url": copart_url,
        "myauto_search_url": myauto_url,
        "direct_search_links": direct_links,
    }
