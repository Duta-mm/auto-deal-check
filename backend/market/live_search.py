"""Live Georgian market search using Gemini Google Search Grounding."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx

from backend.ai.advisor import _get_gemini_config, post_gemini_generate_content

logger = logging.getLogger(__name__)

DEFAULT_LIVE_SEARCH_TIMEOUT = 18.0
_PREFERRED_DOMAINS = ("myauto.ge", "autospot.ge", "autopapa.ge")


def build_direct_search_links(
    make: str | None,
    model: str | None,
    year: int | None = None,
) -> list[dict[str, str]]:
    """Build reliable direct search URLs for major Georgian car marketplaces."""
    terms = " ".join(str(x).strip() for x in (make, model, year) if x)
    q = quote_plus(terms)
    return [
        {
            "site": "MyAuto.ge",
            "url": f"https://www.google.com/search?q={quote_plus('site:myauto.ge ' + terms)}",
        },
        {
            "site": "Autospot.ge",
            "url": f"https://www.google.com/search?q={quote_plus('site:autospot.ge ' + terms)}",
        },
        {
            "site": "Autopapa.ge",
            "url": f"https://www.google.com/search?q={quote_plus('site:autopapa.ge ' + terms)}",
        },
    ] if terms else [
        {"site": "MyAuto.ge", "url": "https://www.myauto.ge"},
        {"site": "Autospot.ge", "url": "https://www.autospot.ge"},
        {"site": "Autopapa.ge", "url": "https://autopapa.ge"},
    ]


def _extract_grounding_listings(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Extract only real, unique HTTP(S) links from Gemini groundingChunks."""
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return []

    grounding = candidates[0].get("groundingMetadata") or {}
    chunks = grounding.get("groundingChunks") or []
    if not isinstance(chunks, list):
        return []

    seen: set[str] = set()
    preferred: list[dict[str, str]] = []
    other: list[dict[str, str]] = []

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

        domain = (urlparse(url).netloc or "").lower().removeprefix("www.")
        title = str(web.get("title") or domain or "განცხადება").strip()
        item = {"title": title, "url": url, "domain": domain}

        if any(domain == d or domain.endswith("." + d) for d in _PREFERRED_DOMAINS):
            preferred.append(item)
        else:
            other.append(item)

    return (preferred + other)[:8]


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
    """Search current Georgian car listings via Gemini Google Search Grounding."""
    query = " ".join(str(x).strip() for x in (year, make, model) if x)
    direct_links = build_direct_search_links(make, model, year)
    api_key, gemini_model = _get_gemini_config()

    if not query:
        return {
            "source": "fallback",
            "query": "",
            "summary_ka": "მიუთითეთ მარკა და მოდელი ძებნისთვის.",
            "listings": [],
            "direct_search_links": direct_links,
        }

    if not api_key:
        return {
            "source": "fallback",
            "query": query,
            "summary_ka": (
                f"ცოცხალი ძებნისთვის საჭიროა GEMINI_API_KEY. მანამდე შეგიძლიათ "
                f"1 კლიკით ნახოთ {query}-ის განცხადებები ქართულ საიტებზე:"
            ),
            "listings": [],
            "direct_search_links": direct_links,
        }

    prompt = (
        f"მოძებნე {query} ავტომობილის რეალური მიმდინარე განცხადებები და ფასები საქართველოში "
        "შემდეგ საიტებზე: myauto.ge, autospot.ge, autopapa.ge. "
        "მოკლედ (2–3 წინადადებით, ქართულად) შეაჯამე ნაპოვნი ფასების რეალური დიაპაზონი USD-ში. "
        "არ მოიგონო ყალბი ლინკები ან ფასები — დაეყრდენი მხოლოდ ძებნის შედეგებს."
    )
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
        listings = _extract_grounding_listings(payload)
        summary = _extract_text_summary(payload)
        if not summary:
            summary = (
                f"ნაპოვნია {len(listings)} წყარო {query}-ის შესახებ საქართველოს ბაზარზე."
                if listings
                else f"{query}-ზე პირდაპირი შედეგი ვერ მოიძებნა — გამოიყენეთ სწრაფი ძებნის ლინკები."
            )
        return {
            "source": "gemini_grounded",
            "query": query,
            "summary_ka": summary,
            "listings": listings,
            "direct_search_links": direct_links,
        }
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("Gemini live market search failed: %s (model=%s)", type(exc).__name__, gemini_model)
        return {
            "source": "fallback",
            "query": query,
            "summary_ka": (
                f"ცოცხალი ძებნა ამჯერად მიუწვდომელია — შეგიძლიათ 1 კლიკით გახსნათ "
                f"{query}-ის ძებნა MyAuto.ge, Autospot.ge და Autopapa.ge-ზე:"
            ),
            "listings": [],
            "direct_search_links": direct_links,
        }
