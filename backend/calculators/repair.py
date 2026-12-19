"""Realistic Tbilisi/Georgia vehicle repair cost estimator by brand tier & damage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class BrandTier(str, Enum):
    """Brand repair cost tier reflecting parts and service prices in Georgia."""

    MASS_MARKET = "mass_market"
    PREMIUM = "premium"
    LUXURY = "luxury"
    EV = "ev"


class DamageType(str, Enum):
    """Primary damage categories mapped to itemized Georgian repair estimates."""

    NONE = "none"
    MINOR_COSMETIC = "minor_cosmetic"
    FRONT_END = "front_end"
    REAR_END = "rear_end"
    SIDE_IMPACT = "side_impact"
    HEAVY_STRUCTURAL = "heavy_structural"


BRAND_TIER_MULTIPLIERS: dict[BrandTier, float] = {
    BrandTier.MASS_MARKET: 1.0,
    BrandTier.PREMIUM: 1.75,
    BrandTier.LUXURY: 2.4,
    BrandTier.EV: 1.65,
}

# Indicative Tbilisi/Georgia base repair costs (USD) for mass_market (1.0x).
_BASE_DAMAGE_COSTS_USD: dict[DamageType, tuple[float, float, float]] = {
    # (parts_usd, bodywork_paint_usd, mechanical_usd)
    DamageType.NONE: (0.0, 0.0, 0.0),
    DamageType.MINOR_COSMETIC: (320.0, 420.0, 0.0),
    DamageType.FRONT_END: (1150.0, 650.0, 0.0),
    DamageType.REAR_END: (850.0, 600.0, 0.0),
    DamageType.SIDE_IMPACT: (900.0, 700.0, 0.0),
    DamageType.HEAVY_STRUCTURAL: (2200.0, 1400.0, 600.0),
}

_AIRBAGS_SURCHARGE_USD: dict[BrandTier, float] = {
    BrandTier.MASS_MARKET: 500.0,
    BrandTier.EV: 750.0,
    BrandTier.PREMIUM: 800.0,
    BrandTier.LUXURY: 950.0,
}

_INOPERABLE_SURCHARGE_USD: dict[BrandTier, float] = {
    BrandTier.MASS_MARKET: 400.0,
    BrandTier.EV: 650.0,
    BrandTier.PREMIUM: 700.0,
    BrandTier.LUXURY: 900.0,
}

_LUXURY_MAKES: frozenset[str] = frozenset(
    {"porsche", "land rover", "range rover", "maserati", "jaguar", "bentley", "ferrari", "lamborghini", "aston martin"}
)
_PREMIUM_MAKES: frozenset[str] = frozenset(
    {"bmw", "mercedes-benz", "mercedes", "audi", "lexus", "infiniti", "cadillac", "volvo", "alfa romeo", "genesis", "acura"}
)
_EV_MAKES: frozenset[str] = frozenset({"tesla", "rivian", "lucid", "polestar"})


DAMAGE_TYPE_LABELS_KA: dict[DamageType, str] = {
    DamageType.NONE: "არა",
    DamageType.MINOR_COSMETIC: "კოსმეტიკური",
    DamageType.FRONT_END: "წინა დაზიანება",
    DamageType.REAR_END: "უკანა დაზიანება",
    DamageType.SIDE_IMPACT: "გვერდითი დაზიანება",
    DamageType.HEAVY_STRUCTURAL: "მძიმე / წყალი / გადაბრუნება",
}


@dataclass(frozen=True)
class RepairBreakdown:
    """Detailed Georgian repair cost estimate broken down by category (USD)."""

    make: str | None
    brand_tier: BrandTier
    brand_multiplier: float
    damage_type: DamageType
    airbags_deployed: bool
    inoperable: bool
    parts_usd: float
    bodywork_paint_usd: float
    airbags_electronics_usd: float
    mechanical_usd: float
    low_usd: float
    mid_usd: float
    high_usd: float

    def to_dict(self) -> dict[str, Any]:
        """Serialize repair breakdown to a JSON-compatible dictionary."""
        raw = asdict(self)
        raw["brand_tier"] = self.brand_tier.value
        raw["damage_type"] = self.damage_type.value
        return raw


def normalize_damage_type(damage_type: DamageType | str) -> DamageType:
    """Convert a string or enum value into ``DamageType``."""
    if isinstance(damage_type, DamageType):
        return damage_type
    cleaned = str(damage_type).strip().lower()
    try:
        return DamageType(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Unsupported damage_type '{damage_type}'. "
            f"Expected one of: {', '.join(d.value for d in DamageType)}."
        ) from exc


def resolve_brand_tier(make: str | None, fuel_type: str | None = None) -> BrandTier:
    """Classify vehicle make into a Tbilisi/Georgia repair cost tier."""
    cleaned = (make or "").strip().lower()
    if cleaned in _LUXURY_MAKES:
        return BrandTier.LUXURY
    if cleaned in _EV_MAKES:
        return BrandTier.EV
    if cleaned in _PREMIUM_MAKES:
        return BrandTier.PREMIUM
    if (fuel_type or "").strip().lower() == "electric" and not cleaned:
        return BrandTier.EV
    return BrandTier.MASS_MARKET


def estimate_repair_cost(
    damage_type: DamageType | str,
    *,
    make: str | None = None,
    fuel_type: str | None = None,
    airbags_deployed: bool = False,
    inoperable: bool = False,
) -> RepairBreakdown:
    """Estimate realistic Georgian repair costs by brand tier, damage, and risk flags."""
    damage_enum = normalize_damage_type(damage_type)
    tier = resolve_brand_tier(make, fuel_type=fuel_type)
    multiplier = BRAND_TIER_MULTIPLIERS[tier]

    base_parts, base_body, base_mech = _BASE_DAMAGE_COSTS_USD[damage_enum]
    parts = round(base_parts * multiplier, 2)
    bodywork = round(base_body * multiplier, 2)
    mechanical = round(base_mech * multiplier, 2)
    airbags_elec = round(_AIRBAGS_SURCHARGE_USD[tier], 2) if airbags_deployed else 0.0
    if inoperable:
        mechanical = round(mechanical + _INOPERABLE_SURCHARGE_USD[tier], 2)

    mid = round(parts + bodywork + airbags_elec + mechanical, 2)
    low = round(mid * 0.80, 2)
    high = round(mid * 1.25, 2)

    return RepairBreakdown(
        make=make.strip() if make else None,
        brand_tier=tier,
        brand_multiplier=multiplier,
        damage_type=damage_enum,
        airbags_deployed=airbags_deployed,
        inoperable=inoperable,
        parts_usd=parts,
        bodywork_paint_usd=bodywork,
        airbags_electronics_usd=airbags_elec,
        mechanical_usd=mechanical,
        low_usd=low,
        mid_usd=mid,
        high_usd=high,
    )
