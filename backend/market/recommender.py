"""Conversational budget-based AI car recommender with Georgian slang support."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from backend.ai.advisor import _get_gemini_config, post_gemini_generate_content
from backend.calculators.import_calculator import (
    ImportCalculationRequest,
    calculate_import_cost,
)
from backend.market.comparison import load_market_catalog
from backend.market.fx import get_usd_to_gel_rate
from backend.market.live_search import build_copart_search_url, build_myauto_search_url

logger = logging.getLogger(__name__)

DEFAULT_BUDGET_USD = 12000.0
MIN_REALISTIC_BID_USD = 1000.0

_BUDGET_RANGE_RE = re.compile(
    r"(?P<low>\d{1,3}(?:[.,\s]\d{3})+|\d+(?:[.,]\d+)?)\s*[-–—]\s*"
    r"(?P<prefix>\$|usd\s*)?(?P<high>\d{1,3}(?:[.,\s]\d{3})+|\d+(?:[.,]\d+)?)\s*"
    r"(?P<k>k|კ|ათას\w*)?\s*(?P<suffix>\$|usd|დოლარ\w*|₾|gel|ლარ\w*)?",
    re.IGNORECASE,
)
_BUDGET_CURRENCY_RE = re.compile(
    r"(?P<prefix>\$|usd\s*|₾\s*)?"
    r"(?P<num>\d{1,3}(?:[.,\s]\d{3})+|\d+(?:[.,]\d+)?)"
    r"\s*(?P<k>k|კ|ათას\w*)?"
    r"\s*(?P<suffix>\$|usd|დოლარ\w*|₾|gel|ლარ\w*)?",
    re.IGNORECASE,
)
_YEAR_PLUS_RE = re.compile(r"\b(20[12]\d)\s*(?:\+|წლიდან|-დან)")

# Georgian slang & aliases for specific models (including luxury models not in budget catalog).
_SLANG_MODELS: tuple[tuple[tuple[str, ...], str, str, str, float | None], ...] = (
    # (keywords, make, model, body_type, min_realistic_georgia_total_usd)
    (("ჯი კლას", "გელენდვაგ", "g-class", "g class", "g63", "g500", "g550", "გ კლას"), "Mercedes-Benz", "G-Class", "suv", 45000.0),
    (("პრიუს", "prius"), "Toyota", "Prius", "sedan", None),
    (("ქემრ", "კამრ", "camry"), "Toyota", "Camry", "sedan", None),
    (("რავ4", "რავ 4", "rav4", "rav 4"), "Toyota", "RAV4", "suv", None),
    (("კოროლ", "corolla"), "Toyota", "Corolla", "sedan", None),
    (("ჰაილენდ", "highlander"), "Toyota", "Highlander", "suv", None),
    (("4რანერ", "ფორრანერ", "4runner"), "Toyota", "4Runner", "suv", None),
    (("სივიკ", "civic"), "Honda", "Civic", "sedan", None),
    (("აკორდ", "accord"), "Honda", "Accord", "sedan", None),
    (("ელანტრ", "elantra"), "Hyundai", "Elantra", "sedan", None),
    (("სონატ", "sonata"), "Hyundai", "Sonata", "sedan", None),
    (("ტუსონ", "tucson"), "Hyundai", "Tucson", "suv", None),
    (("კროსტრეკ", "crosstrek"), "Subaru", "Crosstrek", "suv", None),
    (("ფორესტ", "forester"), "Subaru", "Forester", "suv", None),
    (("აუტბექ", "outback"), "Subaru", "Outback", "suv", None),
    (("მუსტანგ", "mustang"), "Ford", "Mustang", "sedan", None),
    (("კრუზ", "cruze"), "Chevrolet", "Cruze", "sedan", None),
    (("მალიბუ", "malibu"), "Chevrolet", "Malibu", "sedan", None),
    (("რენგლერ", "wrangler"), "Jeep", "Wrangler", "suv", None),
    (("ჩეროკ", "cherokee"), "Jeep", "Grand Cherokee", "suv", None),
    (("მაკან", "macan"), "Porsche", "Macan", "suv", None),
    (("მოდელ 3", "model 3", "model3"), "Tesla", "Model 3", "sedan", None),
    (("მოდელ y", "მოდელ ი", "model y", "modely"), "Tesla", "Model Y", "suv", None),
    (("იქს 5", "x5"), "BMW", "X5", "suv", None),
    (("იქს 3", "x3"), "BMW", "X3", "suv", None),
    (("იქს 1", "x1"), "BMW", "X1", "suv", None),
)

_SLANG_MAKES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("ბმვ", "ბეემვ", "bmw"), "BMW"),
    (("მერსო", "მერსედეს", "mercedes"), "Mercedes-Benz"),
    (("აუდ", "audi"), "Audi"),
    (("პორშ", "porsche"), "Porsche"),
    (("ლექსუს", "lexus"), "Lexus"),
    (("ფოლკსვაგ", "ფოლქსვაგ", "volkswagen", "vw"), "Volkswagen"),
    (("ტოიოტ", "toyota"), "Toyota"),
    (("ჰონდ", "honda"), "Honda"),
    (("ჰიუნდ", "hyundai"), "Hyundai"),
    (("კია", "kia"), "Kia"),
    (("სუბარ", "subaru"), "Subaru"),
    (("მაზდ", "mazda"), "Mazda"),
    (("ნისან", "nissan"), "Nissan"),
    (("ფორდ", "ford"), "Ford"),
    (("შევროლეტ", "შევი", "chevrolet", "chevy"), "Chevrolet"),
    (("ტესლ", "tesla"), "Tesla"),
)


def _normalize_number_token(raw: str) -> float | None:
    cleaned = raw.strip().replace("\u00a0", " ")
    # Dot/comma/space used as thousands separator (e.g. 10.000, 10,000, 10 000, 1 250 000)
    if re.fullmatch(r"\d{1,3}(?:[.,\s]\d{3})+", cleaned):
        cleaned = re.sub(r"[.,\s]", "", cleaned)
    else:
        cleaned = cleaned.replace(" ", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _is_gel_token(prefix: str, suffix: str) -> bool:
    """Detect GEL currency strictly — must NEVER misclassify Georgian 'დოლარ*' (contains 'ლარ')!"""
    combined = f"{prefix} {suffix}".lower()
    if any(usd_tok in combined for usd_tok in ("$", "usd", "დოლარ")):
        return False
    return bool(re.search(r"(?:₾|\bgel\b|\bლარ\w*)", combined))


def _parse_budget_usd(text: str, fx_rate: float) -> float | None:
    if not text:
        return None

    # 1) Ranges like "8-10 ათასი", "8–10k", "$8,000-$10,000" -> take upper bound
    for match in _BUDGET_RANGE_RE.finditer(text):
        prefix = (match.group("prefix") or "").strip().lower()
        suffix = (match.group("suffix") or "").strip().lower()
        k_tok = (match.group("k") or "").strip().lower()
        val = _normalize_number_token(match.group("high"))
        if val is None:
            continue
        if k_tok:
            val *= 1000.0
        if not prefix and not suffix and not k_tok and 1990 <= val <= 2030:
            continue
        if 1000 <= val <= 250000:
            return round(val / fx_rate, 0) if _is_gel_token(prefix, suffix) else round(val, 0)

    best_with_currency: float | None = None
    best_plain: float | None = None

    for match in _BUDGET_CURRENCY_RE.finditer(text):
        prefix = (match.group("prefix") or "").strip().lower()
        suffix = (match.group("suffix") or "").strip().lower()
        k_tok = (match.group("k") or "").strip().lower()
        val = _normalize_number_token(match.group("num"))
        if val is None:
            continue

        if k_tok:
            val *= 1000.0

        # Skip standalone model years (e.g. 2020, 2021) when no currency/multiplier attached
        if not prefix and not suffix and not k_tok and 1990 <= val <= 2030:
            continue
        if val < 1000 or val > 250000:
            continue

        usd_val = round(val / fx_rate, 0) if _is_gel_token(prefix, suffix) else round(val, 0)

        if prefix or suffix or k_tok:
            best_with_currency = usd_val
            break
        if best_plain is None:
            best_plain = usd_val

    return best_with_currency if best_with_currency is not None else best_plain


def parse_preferences(
    query: str = "",
    *,
    fx_rate: float = 2.59,
    total_budget_usd: float | None = None,
    body_type: str | None = None,
    fuel_type: str | None = None,
) -> dict[str, Any]:
    """Parse Georgian/English slang, models, budget, and filters from free text."""
    text = (query or "").strip()
    lower = text.lower()

    # Priority: a budget written explicitly in free-text query ALWAYS overrides the slider!
    query_budget = _parse_budget_usd(text, fx_rate)
    if query_budget is not None:
        parsed_budget = query_budget
    elif total_budget_usd is not None and total_budget_usd > 0:
        parsed_budget = round(float(total_budget_usd), 2)
    else:
        parsed_budget = DEFAULT_BUDGET_USD

    # Detect specific Georgian-slang model requests first (e.g. „ჯი კლასი“)
    requested_make: str | None = None
    requested_model: str | None = None
    implied_body: str | None = None
    requested_min_realistic_usd: float | None = None

    for keywords, mk, mdl, btype, min_usd in _SLANG_MODELS:
        if any(kw in lower for kw in keywords):
            requested_make = mk
            requested_model = mdl
            implied_body = btype
            requested_min_realistic_usd = min_usd
            break

    if requested_make is None:
        for keywords, mk in _SLANG_MAKES:
            if any(kw in lower for kw in keywords):
                requested_make = mk
                break

    # When a specific make or model is detected in the free text, ignore stale
    # dropdown body/fuel filters so queries like "მინდა ქემრი" never get blocked
    # by a previously selected SUV/petrol filter.
    has_explicit_query_entity = requested_make is not None or requested_model is not None

    # Body type
    keyword_body: str | None = None
    if implied_body is not None:
        keyword_body = implied_body
    elif any(w in lower for w in ("პიკაპ", "pickup", "ტრაკი")):
        keyword_body = "pickup"
    elif any(w in lower for w in ("სუვ", "suv", "ჯიპ", "კროსოვ", "crossover", "ოჯახ", "family", "მინივენ")):
        keyword_body = "suv"
    elif any(w in lower for w in ("სედან", "sedan", "კუპე", "ჰეჩბექ")):
        keyword_body = "sedan"

    raw_body = (body_type or "").strip().lower() or None
    if has_explicit_query_entity:
        resolved_body = keyword_body or "any"
    elif raw_body in (None, "any", "all"):
        resolved_body = keyword_body or "any"
    else:
        resolved_body = raw_body

    # Fuel type
    keyword_fuel: str | None = None
    if requested_make == "Tesla" or any(w in lower for w in ("ელექტრ", "electric", "ev", "ტესლ", "tesla")):
        keyword_fuel = "electric"
    elif any(w in lower for w in ("ჰიბრიდ", "hybrid")):
        keyword_fuel = "hybrid"
    elif any(w in lower for w in ("დიზელ", "diesel")):
        keyword_fuel = "diesel"
    elif any(w in lower for w in ("ბენზინ", "petrol", "gas")):
        keyword_fuel = "petrol"

    raw_fuel = (fuel_type or "").strip().lower() or None
    if has_explicit_query_entity:
        resolved_fuel = keyword_fuel or "any"
    elif raw_fuel in (None, "any", "all"):
        resolved_fuel = keyword_fuel or "any"
    else:
        resolved_fuel = raw_fuel

    economy_preferred = any(w in lower for w in ("ეკონომ", "econom", "ცოტა წვ", "დაბალი წვ", "იაფ"))
    family_preferred = any(w in lower for w in ("ოჯახ", "family", "დიდი", "საბარგულ"))

    min_year: int | None = None
    yr_match = _YEAR_PLUS_RE.search(lower)
    if yr_match:
        min_year = int(yr_match.group(1))
    elif any(w in lower for w in ("6 წლამდე", "ახალი", "2020")):
        min_year = 2020

    return {
        "total_budget_usd": parsed_budget,
        "body_type": resolved_body,
        "fuel_type": resolved_fuel,
        "min_year": min_year,
        "economy_preferred": economy_preferred,
        "family_preferred": family_preferred,
        "requested_make": requested_make,
        "requested_model": requested_model,
        "requested_min_realistic_usd": requested_min_realistic_usd,
    }


def solve_max_auction_bid_usd(
    *,
    model_year: int,
    engine_cc: int,
    fuel_type: str,
    vehicle_size: str,
    origin_state: str,
    repair_mid_usd: float,
    total_budget_usd: float,
    usd_to_gel_rate: float,
    auction: str = "copart",
    destination_port: str = "poti",
    declaration_year: int = 2026,
) -> tuple[float, Any] | None:
    """Use binary search over ``calculate_import_cost`` to find max bid within budget."""
    low_bid = 50.0
    high_bid = max(total_budget_usd, 50.0)

    def eval_bid(bid: float) -> Any:
        return calculate_import_cost(
            ImportCalculationRequest(
                auction=auction,
                hammer_price_usd=bid,
                origin_state=origin_state,
                model_year=model_year,
                engine_cc=engine_cc,
                fuel_type=fuel_type,
                destination_port=destination_port,
                vehicle_size=vehicle_size,
                usd_to_gel_rate=usd_to_gel_rate,
                repair_mid_usd=repair_mid_usd,
                declaration_year=declaration_year,
            )
        )

    min_result = eval_bid(low_bid)
    if min_result.all_in_total.mid.usd > total_budget_usd:
        return None

    best_bid = low_bid
    for _ in range(28):
        mid_bid = (low_bid + high_bid) / 2.0
        res = eval_bid(mid_bid)
        if res.all_in_total.mid.usd <= total_budget_usd:
            best_bid = mid_bid
            low_bid = mid_bid
        else:
            high_bid = mid_bid

    snapped_bid = max(50.0, float(int(best_bid // 50) * 50))
    snapped_result = eval_bid(snapped_bid)
    while snapped_bid > 50.0 and snapped_result.all_in_total.mid.usd > total_budget_usd:
        snapped_bid -= 50.0
        snapped_result = eval_bid(snapped_bid)

    return snapped_bid, snapped_result


def _pick_target_year(entry: dict[str, Any], min_year: int | None) -> tuple[int, dict[str, Any]] | None:
    ranges = entry.get("price_ranges") or []
    if not ranges:
        return None

    default_year = int(entry["default_year"])
    target_year = max(default_year, min_year) if min_year is not None else default_year

    for bracket in ranges:
        if bracket["min_year"] <= target_year <= bracket["max_year"]:
            return target_year, bracket

    if min_year is not None:
        eligible = [b for b in ranges if b["max_year"] >= min_year]
        if not eligible:
            return None
        chosen = eligible[0]
        yr = max(min_year, int(chosen["min_year"]))
        return yr, chosen

    chosen = ranges[-1]
    return int(chosen["min_year"]), chosen


def _build_reason_ka(
    *,
    entry: dict[str, Any],
    year: int,
    savings_usd: float,
    max_bid: float,
    customs_usd: float,
    economy_preferred: bool,
) -> str:
    parts: list[str] = []
    fuel = entry["default_fuel_type"]
    age = max(0, 2026 - year)

    if fuel == "electric":
        parts.append("0 ₾ აქციზი და იმპორტი (მხოლოდ 480 ₾ გაფორმება)")
    elif fuel == "hybrid" and age <= 6:
        parts.append("6 წლამდე ჰიბრიდი — 60%-ით დაბალი აქციზი (0.60 ₾/სმ³)")
    elif age <= 6:
        parts.append(f"2026 წ. საბაზისო აქციზი ({age} წ., 1.50 ₾/სმ³)")
    else:
        parts.append(f"გაითვალისწინე: {age} წლისაა (3× აქციზი)")

    if savings_usd >= 1500:
        parts.append(f"ზოგავ ~${savings_usd:,.0f}-ს ბაზართან")
    elif savings_usd > 0:
        parts.append(f"~${savings_usd:,.0f} დანაზოგი")

    if economy_preferred and fuel in ("hybrid", "electric"):
        parts.append("დაბალი საწვავის ხარჯი")

    return " · ".join(parts) if parts else f"მაქს. ბიდი ${max_bid:,.0f}, განბაჟება ~${customs_usd:,.0f}"


def _build_default_advisor_reply(
    query: str,
    prefs: dict[str, Any],
    recommendations: list[dict[str, Any]],
) -> str:
    budget = prefs["total_budget_usd"]
    req_make = prefs["requested_make"]
    req_model = prefs["requested_model"]
    min_real = prefs["requested_min_realistic_usd"]
    body = prefs["body_type"]

    if req_model and min_real and budget < min_real:
        body_ka = "SUV / ჯიპის" if body == "suv" else "ამ კლასის"
        return (
            f"{req_make} {req_model} ${budget:,.0f} ბიუჯეტში რეალურად არ ჯდება — "
            f"აშშ-დან ჩამოყვანისა და განბაჟების გათვალისწინებით რეალური მინიმუმი ~${min_real:,.0f}+ იწყება "
            f"(დამატებით მაღალია ძრავის აქციზი და სერვისის ხარჯი). "
            f"ამის ნაცვლად შეგირჩიეთ იმავე {body_ka} კლასის საუკეთესო რეალისტური ალტერნატივები."
        )

    if req_model and not any(
        r["model"].lower() == req_model.lower() for r in recommendations
    ):
        return (
            f"„{req_make or ''} {req_model}“ ${budget:,.0f} ბიუჯეტში (2026 წლის განბაჟებითა და რემონტით) "
            f"ამჟამად ვერ ჯდება რეალისტურ აუქციონის ბიდზე. ქვემოთ ნახეთ იმავე კლასის საუკეთესო ალტერნატივები."
        )

    if not recommendations:
        return (
            f"${budget:,.0f} ბიუჯეტით არჩეულ ფილტრებში რეალისტური ვარიანტი ვერ მოიძებნა. "
            "სცადეთ ბიუჯეტის გაზრდა ან კუზაოს/საწვავის ფილტრის მოხსნა."
        )

    return (
        f"${budget:,.0f} სრული ბიუჯეტისთვის (2026 წლის განბაჟებითა და რემონტით) "
        f"შეირჩა {len(recommendations)} ყველაზე რეალისტური და მომგებიანი ვარიანტი."
    )


def _refine_with_gemini(
    query: str,
    prefs: dict[str, Any],
    recommendations: list[dict[str, Any]],
    *,
    client: httpx.Client | None = None,
) -> tuple[str | None, bool]:
    api_key, model = _get_gemini_config()
    if not api_key:
        return None, False

    compact = [
        {
            "car": f"{r['year']} {r['make']} {r['model']}",
            "body": r["vehicle_size"],
            "fuel": r["fuel_type"],
            "max_bid": r["max_auction_bid_usd"],
            "total": r["estimated_total_usd"],
            "market": r["georgian_market_median_usd"],
            "savings": r["estimated_savings_usd"],
            "customs": r["customs_usd"],
        }
        for r in recommendations
    ]
    req_make = prefs["requested_make"]
    req_model = prefs["requested_model"]
    requested_match = next(
        (
            r
            for r in recommendations
            if req_model and r["model"].lower() == req_model.lower()
        ),
        None,
    )
    if requested_match is not None:
        factual_line = (
            f"მნიშვნელოვანი ფაქტი: {requested_match['year']} {requested_match['make']} {requested_match['model']} "
            f"რეალურად ჯდება ბიუჯეტში! მაქს. ბიდია ${requested_match['max_auction_bid_usd']:,.0f}, "
            f"სრული ფასი საქართველოში ~${requested_match['estimated_total_usd']:,.0f}. "
            "არასოდეს დაწერო რომ შეუძლებელია ან არ ჯდება ბიუჯეტში!\n"
        )
    else:
        factual_line = ""

    prompt = (
        "შენ ხარ AUTO DEAL CHECK-ის ავტო-მრჩეველი (Copart/IAAI → საქართველო, 2026 წლის კანონი №1477: "
        "6 წელზე ძველზე 3× აქციზი, EV LHD 0 ₾ აქციზი, RS.ge 480 ₾). "
        f'მომხმარებლის მოთხოვნა: "{query or "ბიუჯეტური და მომგებიანი მანქანა"}". '
        f"ბიუჯეტი სულ საქართველოში: ${prefs['total_budget_usd']:,.0f}. "
        f"მოთხოვნილი ბრენდი/მოდელი: {req_make} {req_model}. "
        + factual_line
        + "დაწერე:\n"
        "1) advisor_reply_ka — პირდაპირი, ადამიანური, გულწრფელი 2–3 წინადადებიანი პასუხი ქართულად "
        "(თუ მოთხოვნილი მოდელი ბიუჯეტში არ ჯდება, აუხსენი რატომ და რა არის რეალური მინიმუმი).\n"
        "2) reasons — ზუსტად იმდენივე მოკლე ქართული ახსნა (მაქს. 14 სიტყვა), რამდენიც ქვემოთ მოცემული მანქანაა. არ შეცვალო რიცხვები.\n"
        'დააბრუნე მხოლოდ JSON: {"advisor_reply_ka":"...","reasons":["..."]}.\n'
        f"{json.dumps(compact, ensure_ascii=False)}"
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
    }

    try:
        payload, _ = post_gemini_generate_content(
            body,
            api_key=api_key,
            model=model,
            timeout=12.0,
            client=client,
        )
        raw = payload["candidates"][0]["content"]["parts"][0]["text"]
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE | re.DOTALL).strip()
        parsed = json.loads(cleaned)
        reply = str(parsed.get("advisor_reply_ka") or "").strip() or None
        reasons = parsed.get("reasons")
        if isinstance(reasons, list) and len(reasons) == len(recommendations):
            for rec, reason in zip(recommendations, reasons):
                text = str(reason).strip()
                if text:
                    rec["reason_ka"] = text
        return reply, bool(reply or (isinstance(reasons, list) and len(reasons) == len(recommendations)))
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("Gemini recommender refinement failed: %s (model=%s)", type(exc).__name__, model)
        return None, False


def recommend_cars(
    query: str = "",
    *,
    total_budget_usd: float | None = None,
    body_type: str | None = None,
    fuel_type: str | None = None,
    usd_to_gel_rate: float | None = None,
    top_n: int = 6,
    use_gemini: bool = True,
    gemini_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Recommend realistic US-import vehicles matching user intent and total budget."""
    if usd_to_gel_rate is not None and usd_to_gel_rate > 0:
        fx_rate = float(usd_to_gel_rate)
        rate_source = "custom"
    else:
        fx = get_usd_to_gel_rate()
        fx_rate = fx.rate
        rate_source = fx.source

    prefs = parse_preferences(
        query,
        fx_rate=fx_rate,
        total_budget_usd=total_budget_usd,
        body_type=body_type,
        fuel_type=fuel_type,
    )
    budget = prefs["total_budget_usd"]
    wanted_body = prefs["body_type"]
    wanted_fuel = prefs["fuel_type"]
    min_year = prefs["min_year"]
    req_make = prefs["requested_make"]
    req_model = prefs["requested_model"]

    candidates: list[tuple[float, dict[str, Any]]] = []

    for entry in load_market_catalog():
        # Never show mismatched body class (e.g. Sedan Tesla when user asks for SUV / G-Class).
        if wanted_body != "any" and entry["default_vehicle_size"] != wanted_body:
            continue
        if wanted_fuel != "any" and entry["default_fuel_type"] != wanted_fuel:
            continue

        picked = _pick_target_year(entry, min_year)
        if picked is None:
            continue
        year, bracket = picked

        solved = solve_max_auction_bid_usd(
            model_year=year,
            engine_cc=int(entry["default_engine_cc"]),
            fuel_type=entry["default_fuel_type"],
            vehicle_size=entry["default_vehicle_size"],
            origin_state="GA",
            repair_mid_usd=float(entry["default_repair_mid_usd"]),
            total_budget_usd=budget,
            usd_to_gel_rate=fx_rate,
            auction="copart",
            destination_port="poti",
            declaration_year=2026,
        )
        if solved is None:
            continue

        max_bid, calc_result = solved
        if max_bid < MIN_REALISTIC_BID_USD:
            continue

        market_median = float(bracket["median_usd"])
        total_usd = round(calc_result.all_in_total.mid.usd, 2)
        total_gel = round(calc_result.all_in_total.mid.gel, 2)
        customs_usd = round(calc_result.customs_total.usd, 2)
        savings_usd = round(market_median - total_usd, 2)

        is_exact_requested = bool(
            req_model and entry["model"].lower() == req_model.lower()
        )
        ref_bid = float(entry["default_hammer_price_usd"])
        bid_coverage = max_bid / ref_bid if ref_bid > 0 else 1.0
        if not is_exact_requested and bid_coverage < 0.45:
            continue

        score = 0.0
        score += min(savings_usd, 8000.0) / 1000.0
        score += 2.0 if (2026 - year) <= 6 else -1.5
        score += 1.5 if bid_coverage >= 0.85 else (bid_coverage * 1.5)
        if req_make and entry["make"].lower() == req_make.lower():
            score += 3.0
        if is_exact_requested:
            score += 100.0
        if entry["default_fuel_type"] in ("hybrid", "electric") and prefs["economy_preferred"]:
            score += 2.5
        if entry["default_fuel_type"] == "electric":
            score += 0.8
        if entry["default_engine_cc"] <= 2000 and prefs["economy_preferred"]:
            score += 1.0
        if entry["default_vehicle_size"] == "suv" and prefs["family_preferred"]:
            score += 2.0

        rec = {
            "id": entry["id"],
            "make": entry["make"],
            "model": entry["model"],
            "year": year,
            "engine_cc": int(entry["default_engine_cc"]),
            "fuel_type": entry["default_fuel_type"],
            "vehicle_size": entry["default_vehicle_size"],
            "origin_state": "GA",
            "auction": "copart",
            "repair_mid_usd": float(entry["default_repair_mid_usd"]),
            "max_auction_bid_usd": round(max_bid, 2),
            "estimated_total_usd": total_usd,
            "estimated_total_gel": total_gel,
            "georgian_market_median_usd": market_median,
            "estimated_savings_usd": savings_usd,
            "customs_usd": customs_usd,
            "copart_search_url": build_copart_search_url(entry["make"], entry["model"], year),
            "myauto_search_url": build_myauto_search_url(entry["make"], entry["model"], year),
            "reason_ka": _build_reason_ka(
                entry=entry,
                year=year,
                savings_usd=savings_usd,
                max_bid=max_bid,
                customs_usd=customs_usd,
                economy_preferred=prefs["economy_preferred"],
            ),
        }
        candidates.append((1 if is_exact_requested else 0, score, rec))

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    top_recs = [rec for _, _, rec in candidates[:top_n]]

    # Zero dead-end guarantee: if exact budget yields 0 cars, compute closest realistic alternatives
    closest_alternatives: list[dict[str, Any]] = []
    min_realistic_budget_usd: float | None = None
    if not top_recs:
        alt_pool: list[tuple[float, dict[str, Any]]] = []
        for entry in load_market_catalog():
            if wanted_body != "any" and entry["default_vehicle_size"] != wanted_body:
                continue
            if wanted_fuel != "any" and entry["default_fuel_type"] != wanted_fuel:
                continue
            picked = _pick_target_year(entry, min_year)
            if picked is None:
                continue
            year, bracket = picked
            realistic_bid = max(MIN_REALISTIC_BID_USD, float(entry["default_hammer_price_usd"]) * 0.72)
            calc_res = calculate_import_cost(
                ImportCalculationRequest(
                    auction="copart",
                    hammer_price_usd=round(realistic_bid, 0),
                    origin_state="GA",
                    model_year=year,
                    engine_cc=int(entry["default_engine_cc"]),
                    fuel_type=entry["default_fuel_type"],
                    destination_port="poti",
                    vehicle_size=entry["default_vehicle_size"],
                    usd_to_gel_rate=fx_rate,
                    repair_mid_usd=float(entry["default_repair_mid_usd"]),
                    declaration_year=2026,
                )
            )
            total_usd = round(calc_res.all_in_total.mid.usd, 2)
            over_usd = round(max(0.0, total_usd - budget), 2)
            market_median = float(bracket["median_usd"])
            alt_pool.append(
                (
                    total_usd,
                    {
                        "id": entry["id"],
                        "make": entry["make"],
                        "model": entry["model"],
                        "year": year,
                        "engine_cc": int(entry["default_engine_cc"]),
                        "fuel_type": entry["default_fuel_type"],
                        "vehicle_size": entry["default_vehicle_size"],
                        "origin_state": "GA",
                        "auction": "copart",
                        "repair_mid_usd": float(entry["default_repair_mid_usd"]),
                        "max_auction_bid_usd": round(realistic_bid, 0),
                        "estimated_total_usd": total_usd,
                        "estimated_total_gel": round(calc_res.all_in_total.mid.gel, 2),
                        "georgian_market_median_usd": market_median,
                        "estimated_savings_usd": round(market_median - total_usd, 2),
                        "customs_usd": round(calc_res.customs_total.usd, 2),
                        "over_budget_usd": over_usd,
                        "copart_search_url": build_copart_search_url(entry["make"], entry["model"], year),
                        "myauto_search_url": build_myauto_search_url(entry["make"], entry["model"], year),
                    },
                )
            )
        alt_pool.sort(key=lambda pair: pair[0])
        closest_alternatives = [item for _, item in alt_pool[:3]]
        if closest_alternatives:
            import math
            raw_min = closest_alternatives[0]["estimated_total_usd"]
            min_realistic_budget_usd = float(math.ceil(raw_min / 500.0) * 500)

    advisor_reply = _build_default_advisor_reply(query, prefs, top_recs)
    if not top_recs and min_realistic_budget_usd is not None and not (req_model and prefs["requested_min_realistic_usd"]):
        advisor_reply = (
            f"${budget:,.0f} ბიუჯეტით ზუსტი ვარიანტი ვერ მოიძებნა, მაგრამ ქვემოთ ნახეთ "
            f"{len(closest_alternatives)} უახლოესი რეალური ალტერნატივა "
            f"(მინიმალური რეალური ბიუჯეტი: ~${min_realistic_budget_usd:,.0f})."
        )
    source = "rule_based"
    if use_gemini and top_recs:
        gemini_reply, ok = _refine_with_gemini(query, prefs, top_recs, client=gemini_client)
        if ok:
            source = "gemini"
        if gemini_reply:
            advisor_reply = gemini_reply

    return {
        "source": source,
        "advisor_reply_ka": advisor_reply,
        "parsed_preferences": prefs,
        "parsed_budget_usd": budget,
        "usd_to_gel_rate": fx_rate,
        "rate_source": rate_source,
        "recommendations": top_recs,
        "closest_alternatives": closest_alternatives,
        "min_realistic_budget_usd": min_realistic_budget_usd,
    }
