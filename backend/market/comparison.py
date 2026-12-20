"""Georgian local market price comparison and preset catalog."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

PRICES_FILE = Path(__file__).resolve().parent / "georgia_prices.json"

INDICATIVE_NOTE = (
    "შენიშვნა: ქართული ბაზრის ფასი საორიენტაციოა — ზუსტი შედარებისთვის "
    "გადაამოწმეთ მიმდინარე განცხადებები MyAuto.ge-ზე."
)


@dataclass(frozen=True)
class MarketComparisonResult:
    """Comparison outcome between estimated import cost and Georgian market price."""

    verdict: str  # "great_deal" | "borderline" | "overpriced" | "no_market_data"
    verdict_label: str
    verdict_description: str
    import_cost_usd: float
    market_source: str | None = None  # "custom" | "catalog" | None
    market_low_usd: float | None = None
    market_median_usd: float | None = None
    market_high_usd: float | None = None
    savings_usd: float | None = None
    savings_pct: float | None = None
    matched_model: str | None = None
    matched_year_range: str | None = None
    note: str = INDICATIVE_NOTE

    def to_dict(self) -> dict[str, Any]:
        """Serialize comparison result into a JSON-compatible dictionary."""
        return asdict(self)


def _normalize_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


@lru_cache(maxsize=1)
def load_market_catalog() -> tuple[dict[str, Any], ...]:
    """Load the Georgian market reference price catalog from JSON."""
    data = json.loads(PRICES_FILE.read_text(encoding="utf-8"))
    models = data.get("models", [])
    return tuple(models)


def get_vehicle_presets() -> list[dict[str, Any]]:
    """Return 1-click preset definitions for the calculator frontend."""
    presets: list[dict[str, Any]] = []
    for entry in load_market_catalog():
        presets.append(
            {
                "id": entry["id"],
                "label": f"{entry['make']} {entry['model']}",
                "make": entry["make"],
                "model": entry["model"],
                "model_year": entry["default_year"],
                "engine_cc": entry["default_engine_cc"],
                "fuel_type": entry["default_fuel_type"],
                "vehicle_size": entry["default_vehicle_size"],
                "auction": entry["default_auction"],
                "origin_state": entry["default_state"],
                "hammer_price_usd": entry["default_hammer_price_usd"],
                "repair_mid_usd": entry["default_repair_mid_usd"],
            }
        )
    return presets


def _match_make(entry_make: str, query_make: str) -> bool:
    em = _normalize_token(entry_make)
    qm = _normalize_token(query_make)
    if not qm:
        return False
    if em == qm:
        return True
    # Allow "mercedes" to match "mercedes benz"
    if em.startswith(qm + " ") or qm.startswith(em + " "):
        return True
    return False


def _model_match_score(entry: dict[str, Any], query_model: str) -> int:
    """Return specificity score (>0 on match, 0 on no match); higher beats shorter prefixes."""
    qm = _normalize_token(query_model)
    if not qm:
        return 0

    candidates = [entry["model"], *entry.get("aliases", [])]
    norm_candidates = [_normalize_token(c) for c in candidates if _normalize_token(c)]
    for nc in norm_candidates:
        if qm == nc:
            return 1000 + len(nc)

    base_model = _normalize_token(entry["model"])
    if not base_model:
        return 0

    # Prevent distinct SUV/crossover models (e.g. "Corolla Cross") from matching sedan "Corolla".
    if "cross" in qm.split() and "cross" not in base_model.split():
        return 0

    if qm.startswith(base_model + " ") or qm.replace(" ", "") == base_model.replace(" ", ""):
        return len(base_model)
    return 0


def _match_model(entry: dict[str, Any], query_model: str) -> bool:
    return _model_match_score(entry, query_model) > 0


def find_catalog_entry(
    make: str | None,
    model: str | None,
) -> dict[str, Any] | None:
    """Locate the most specific matching catalog entry for ``(make, model)``."""
    if not make or not model:
        return None
    best_entry: dict[str, Any] | None = None
    best_score = 0
    for entry in load_market_catalog():
        if not _match_make(entry["make"], make):
            continue
        score = _model_match_score(entry, model)
        if score > best_score:
            best_score = score
            best_entry = entry
    return best_entry


def find_market_price_range(
    make: str | None,
    model: str | None,
    year: int | None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Locate a matching catalog entry and year bracket for ``(make, model, year)``."""
    if not make or not model or year is None:
        return None

    entry = find_catalog_entry(make, model)
    if entry is None:
        return None

    ranges = entry.get("price_ranges", [])
    if not ranges:
        return None

    for bracket in ranges:
        if bracket["min_year"] <= year <= bracket["max_year"]:
            return entry, bracket

    return None


def _classify_verdict(savings_usd: float, savings_pct: float) -> tuple[str, str, str]:
    if savings_pct >= 12.0 or savings_usd >= 1500.0:
        return (
            "great_deal",
            "🟢 მომგებიანი გარიგება",
            "ჩამოყვანის სავარაუდო ფასი მნიშვნელოვნად დაბალია ქართულ საბაზრო ფასზე.",
        )
    if savings_pct >= 3.0:
        return (
            "borderline",
            "🟡 საზღვარზეა",
            "დანაზოგი ზომიერია (3%–12%) — განსაკუთრებული ყურადღება მიაქციე რემონტის ხარჯს.",
        )
    return (
        "overpriced",
        "🔴 არ ღირს",
        "ადგილზე ყიდვა უფრო იაფია ან თითქმის იგივე ჯდება, რაც ჩამოყვანა.",
    )


def compare_with_georgian_market(
    import_cost_usd: float,
    *,
    make: str | None = None,
    model: str | None = None,
    year: int | None = None,
    custom_market_price_usd: float | None = None,
) -> MarketComparisonResult:
    """Compare an estimated import cost (USD) against the Georgian market price."""
    cost = round(float(import_cost_usd), 2)

    if custom_market_price_usd is not None:
        market_median = round(float(custom_market_price_usd), 2)
        if market_median <= 0:
            raise ValueError("custom_market_price_usd must be a positive number.")
        savings_usd = round(market_median - cost, 2)
        savings_pct = round((savings_usd / market_median) * 100.0, 1)
        verdict, label, desc = _classify_verdict(savings_usd, savings_pct)
        return MarketComparisonResult(
            verdict=verdict,
            verdict_label=label,
            verdict_description=desc,
            import_cost_usd=cost,
            market_source="custom",
            market_low_usd=market_median,
            market_median_usd=market_median,
            market_high_usd=market_median,
            savings_usd=savings_usd,
            savings_pct=savings_pct,
            matched_model=f"{make} {model}".strip() if (make or model) else None,
            matched_year_range=str(year) if year is not None else None,
            note=INDICATIVE_NOTE,
        )

    matched = find_market_price_range(make, model, year)
    if matched is None:
        return MarketComparisonResult(
            verdict="no_market_data",
            verdict_label="⚪ საბაზრო მონაცემი არ მოიძებნა",
            verdict_description=(
                "ეს მოდელი/წელი ბაზაში არ არის. ზუსტი შედარებისთვის მიუთითეთ "
                "MyAuto-ზე ნანახი ფასი."
            ),
            import_cost_usd=cost,
            market_source=None,
            note=INDICATIVE_NOTE,
        )

    entry, bracket = matched
    low = float(bracket["low_usd"])
    median = float(bracket["median_usd"])
    high = float(bracket["high_usd"])
    savings_usd = round(median - cost, 2)
    savings_pct = round((savings_usd / median) * 100.0, 1)
    verdict, label, desc = _classify_verdict(savings_usd, savings_pct)

    return MarketComparisonResult(
        verdict=verdict,
        verdict_label=label,
        verdict_description=desc,
        import_cost_usd=cost,
        market_source="catalog",
        market_low_usd=low,
        market_median_usd=median,
        market_high_usd=high,
        savings_usd=savings_usd,
        savings_pct=savings_pct,
        matched_model=f"{entry['make']} {entry['model']}",
        matched_year_range=f"{bracket['min_year']}–{bracket['max_year']}",
        note=INDICATIVE_NOTE,
    )
