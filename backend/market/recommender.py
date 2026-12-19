"""Budget-based AI car recommender using binary search over the real 2026 calculator."""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from backend.ai.advisor import DEFAULT_GEMINI_MODEL, GEMINI_API_URL, load_dotenv_file
from backend.calculators.import_calculator import (
    ImportCalculationRequest,
    calculate_import_cost,
)
from backend.market.comparison import find_market_price_range, load_market_catalog
from backend.market.fx import get_usd_to_gel_rate

DEFAULT_BUDGET_USD = 12000.0
MIN_REALISTIC_BID_USD = 1000.0

_BUDGET_CURRENCY_RE = re.compile(
    r"(?P<prefix>\$|usd\s*)?(?P<num>\d{1,3}(?:[,\s]\d{3})+|\d+(?:\.\d+)?)\s*(?P<k>k|ათასი|ათას)?\s*(?P<suffix>\$|usd|დოლარ\w*|₾|gel|ლარ\w*)?",
    re.IGNORECASE,
)

_YEAR_PLUS_RE = re.compile(r"\b(20[12]\d)\s*(?:\+|წლიდან|-დან)")


def _parse_budget_usd(text: str, fx_rate: float) -> float | None:
    if not text:
        return None

    best_with_currency: float | None = None
    best_plain: float | None = None

    for match in _BUDGET_CURRENCY_RE.finditer(text):
        prefix = (match.group("prefix") or "").strip().lower()
        suffix = (match.group("suffix") or "").strip().lower()
        k_tok = (match.group("k") or "").strip().lower()
        num_str = re.sub(r"[,\s]", "", match.group("num"))

        try:
            val = float(num_str)
        except ValueError:
            continue

        if k_tok:
            val *= 1000.0

        # Skip bare model years like "2020+" or "2022"
        if not prefix and not suffix and not k_tok and 1990 <= val <= 2030:
            continue
        if val < 1000 or val > 250000:
            continue

        is_gel = any(tok in suffix for tok in ("₾", "gel", "ლარ"))
        usd_val = round(val / fx_rate, 0) if is_gel else round(val, 0)

        if prefix or suffix or k_tok:
            best_with_currency = usd_val
            break
        if best_plain is None:
            best_plain = usd_val

    return best_with_currency if best_with_currency is not None else best_plain


def parse_preferences(
    query: str = "",
    *,
    fx_rate: float = 2.70,
    total_budget_usd: float | None = None,
    body_type: str | None = None,
    fuel_type: str | None = None,
) -> dict[str, Any]:
    """Parse Georgian/English free-text preferences combined with explicit filters."""
    text = (query or "").strip()
    lower = text.lower()

    parsed_budget = (
        round(float(total_budget_usd), 2)
        if total_budget_usd is not None and total_budget_usd > 0
        else _parse_budget_usd(text, fx_rate)
    )
    if parsed_budget is None:
        parsed_budget = DEFAULT_BUDGET_USD

    # Body type
    resolved_body = (body_type or "").strip().lower() or None
    if resolved_body in (None, "any", "all"):
        if any(w in lower for w in ("პიკაპ", "pickup", "ტრაკი")):
            resolved_body = "pickup"
        elif any(w in lower for w in ("სუვ", "suv", "ჯიპ", "კროსოვ", "crossover", "ოჯახ", "family", "მინივენ")):
            resolved_body = "suv"
        elif any(w in lower for w in ("სედან", "sedan", "კუპე", "ჰეჩბექ")):
            resolved_body = "sedan"
        else:
            resolved_body = "any"

    # Fuel type
    resolved_fuel = (fuel_type or "").strip().lower() or None
    if resolved_fuel in (None, "any", "all"):
        if any(w in lower for w in ("ელექტრ", "electric", "ev", "ტესლ", "tesla")):
            resolved_fuel = "electric"
        elif any(w in lower for w in ("ჰიბრიდ", "hybrid")):
            resolved_fuel = "hybrid"
        elif any(w in lower for w in ("დიზელ", "diesel")):
            resolved_fuel = "diesel"
        elif any(w in lower for w in ("ბენზინ", "petrol", "gas")):
            resolved_fuel = "petrol"
        else:
            resolved_fuel = "any"

    economy_preferred = any(w in lower for w in ("ეკონომ", "econom", "ცოტა წვ", "დაბალი წვ", "იაფი"))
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

    # Round down cleanly to nearest $50 increment and verify exact fit.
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


def _refine_reasons_with_gemini(
    query: str,
    recommendations: list[dict[str, Any]],
    *,
    client: httpx.Client | None = None,
) -> bool:
    load_dotenv_file()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not recommendations:
        return False

    model = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    compact = [
        {
            "idx": i,
            "car": f"{r['year']} {r['make']} {r['model']}",
            "fuel": r["fuel_type"],
            "max_bid": r["max_auction_bid_usd"],
            "total": r["estimated_total_usd"],
            "market": r["georgian_market_median_usd"],
            "savings": r["estimated_savings_usd"],
            "customs": r["customs_usd"],
        }
        for i, r in enumerate(recommendations)
    ]
    prompt = (
        "მომხმარებელი ეძებს მანქანას: "
        f'"{query or "ბიუჯეტური და მომგებიანი ვარიანტი"}". '
        "ქვემოთ მოცემული ავტომობილებისთვის დაწერე თითოეულზე 1 მოკლე, ბუნებრივი ქართული წინადადება "
        "(მაქს. 14 სიტყვა), რატომ ღირს არჩევანად. არ შეცვალო რიცხვები. "
        'დააბრუნე მხოლოდ JSON: {"reasons": ["...", "..."]}.\n'
        f"{json.dumps(compact, ensure_ascii=False)}"
    )
    url = GEMINI_API_URL.format(model=model)
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}

    try:
        if client is not None:
            resp = client.post(url, json=body, headers=headers, timeout=10.0)
        else:
            with httpx.Client(timeout=10.0) as http_client:
                resp = http_client.post(url, json=body, headers=headers)
        resp.raise_for_status()
        raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw)
        reasons = parsed.get("reasons")
        if not isinstance(reasons, list) or len(reasons) != len(recommendations):
            return False
        for rec, reason in zip(recommendations, reasons):
            cleaned = str(reason).strip()
            if cleaned:
                rec["reason_ka"] = cleaned
        return True
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return False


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
    """Recommend top realistic US-import vehicles fitting the user's total budget."""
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

    candidates: list[tuple[float, dict[str, Any]]] = []

    for entry in load_market_catalog():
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

        # Realism check: skip cars whose market value is drastically above budget
        # (where max_bid wouldn't realistically win even a salvage unit).
        ref_bid = float(entry["default_hammer_price_usd"])
        bid_coverage = max_bid / ref_bid if ref_bid > 0 else 1.0
        if bid_coverage < 0.45:
            continue

        score = 0.0
        score += min(savings_usd, 8000.0) / 1000.0
        score += 2.0 if (2026 - year) <= 6 else -1.5
        score += 1.5 if bid_coverage >= 0.85 else (bid_coverage * 1.5)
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
            "reason_ka": _build_reason_ka(
                entry=entry,
                year=year,
                savings_usd=savings_usd,
                max_bid=max_bid,
                customs_usd=customs_usd,
                economy_preferred=prefs["economy_preferred"],
            ),
        }
        candidates.append((score, rec))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    top_recs = [rec for _, rec in candidates[:top_n]]

    source = "rule_based"
    if use_gemini and top_recs and _refine_reasons_with_gemini(query, top_recs, client=gemini_client):
        source = "gemini"

    return {
        "source": source,
        "parsed_preferences": prefs,
        "usd_to_gel_rate": fx_rate,
        "rate_source": rate_source,
        "recommendations": top_recs,
    }
