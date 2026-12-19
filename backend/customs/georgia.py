"""Georgian vehicle customs clearance and registration calculator.

All tax coefficients, exemptions, and fixed agency fees in this module are
configurable defaults and MUST be verified against official Revenue Service of
Georgia (RS.ge) and MIA Service Agency (sa.gov.ge) tables (see ``VERIFY:``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class FuelType(str, Enum):
    """Supported vehicle fuel/powertrain types for Georgian customs rules."""

    PETROL = "petrol"
    DIESEL = "diesel"
    HYBRID = "hybrid"
    ELECTRIC = "electric"


# VERIFY: Confirm exact per-cm³ excise rates (GEL) by vehicle age on RS.ge
# (Tax Code of Georgia, Article 188).
DEFAULT_EXCISE_RATES_BY_AGE_GEL: dict[int, float] = {
    0: 1.50,
    1: 1.50,
    2: 1.50,
    3: 1.40,
    4: 1.20,
    5: 1.00,
    6: 0.80,
    7: 0.80,
    8: 0.80,
    9: 0.90,
    10: 1.10,
    11: 1.30,
    12: 1.50,
    13: 1.80,
    14: 2.10,
    15: 2.40,
}


@dataclass(frozen=True)
class GeorgiaCustomsConfig:
    """Configurable coefficients and fixed fees for Georgian customs (GEL)."""

    excise_rates_by_age_gel: dict[int, float] = field(
        default_factory=lambda: dict(DEFAULT_EXCISE_RATES_BY_AGE_GEL)
    )
    # VERIFY: Confirm diesel excise multiplier matches current RS.ge legislation.
    diesel_excise_multiplier: float = 1.0
    # VERIFY: Confirm hybrid discount (commonly 60% off -> 0.40x) and age cutoff (<= 6 yrs) on RS.ge.
    hybrid_excise_multiplier: float = 0.40
    hybrid_discount_max_age_years: int = 6
    # VERIFY: Confirm right-hand-drive excise multiplier (commonly 3.0x) on RS.ge.
    right_hand_drive_excise_multiplier: float = 3.0
    # VERIFY: Confirm import duty formula: engine_cc * (base + age_years * age_step) GEL on RS.ge.
    import_duty_base_per_cc_gel: float = 0.05
    import_duty_age_per_cc_gel: float = 0.0025
    # VERIFY: Confirm EV exemption scope (excise, import duty, registration) on RS.ge & sa.gov.ge.
    electric_excise_exempt: bool = True
    electric_import_duty_exempt: bool = True
    # VERIFY: Confirm customs declaration/service fees (often tiered by customs value) on RS.ge.
    default_customs_service_fee_gel: float = 150.0
    # VERIFY: Confirm customs expert/inspection fee on RS.ge.
    inspection_fee_gel: float = 20.0
    # VERIFY: Confirm vehicle registration fees (tech passport, plates, service) on sa.gov.ge.
    registration_certificate_gel: float = 100.0
    license_plates_gel: float = 80.0
    registration_service_fee_gel: float = 22.0


@dataclass(frozen=True)
class GeorgiaCustomsBreakdown:
    """Itemized Georgian customs clearance and registration result."""

    model_year: int
    reference_year: int
    vehicle_age_years: int
    engine_cc: int
    fuel_type: FuelType
    is_right_hand_drive: bool
    excise_rate_per_cc_gel: float
    excise_multiplier: float
    excise_gel: float
    import_duty_gel: float
    customs_service_fee_gel: float
    inspection_fee_gel: float
    registration_gel: float
    total_gel: float
    total_usd: float


DEFAULT_GEORGIA_CUSTOMS_CONFIG = GeorgiaCustomsConfig()


def _round_money(value: float) -> float:
    return round(value, 2)


def normalize_fuel_type(fuel_type: FuelType | str) -> FuelType:
    """Convert a fuel enum or string identifier to ``FuelType``."""
    if isinstance(fuel_type, FuelType):
        return fuel_type
    if isinstance(fuel_type, str):
        cleaned = fuel_type.strip().lower()
        try:
            return FuelType(cleaned)
        except ValueError as exc:
            raise ValueError(
                f"Unsupported fuel type '{fuel_type}'. "
                "Expected 'petrol', 'diesel', 'hybrid', or 'electric'."
            ) from exc
    raise ValueError(f"Unsupported fuel type class: {type(fuel_type).__name__}.")


def _lookup_excise_rate(age_years: int, rates_by_age: dict[int, float]) -> float:
    if not rates_by_age:
        raise ValueError("excise_rates_by_age_gel must not be empty.")
    min_age = min(rates_by_age)
    max_age = max(rates_by_age)
    clamped_age = min(max(age_years, min_age), max_age)
    return rates_by_age[clamped_age]


def calculate_georgia_customs(
    model_year: int,
    engine_cc: int,
    fuel_type: FuelType | str,
    usd_to_gel_rate: float,
    *,
    is_right_hand_drive: bool = False,
    reference_year: int | None = None,
    customs_service_fee_gel: float | None = None,
    config: GeorgiaCustomsConfig | None = None,
) -> GeorgiaCustomsBreakdown:
    """Calculate Georgian customs clearance and registration costs in GEL and USD."""
    fuel_enum = normalize_fuel_type(fuel_type)
    cfg = config if config is not None else DEFAULT_GEORGIA_CUSTOMS_CONFIG
    ref_year = date.today().year if reference_year is None else reference_year

    if not math.isfinite(usd_to_gel_rate) or usd_to_gel_rate <= 0:
        raise ValueError("usd_to_gel_rate must be a positive finite number.")
    if model_year < 1900 or model_year > ref_year + 1:
        raise ValueError(
            f"model_year must be between 1900 and {ref_year + 1} (got {model_year})."
        )
    if engine_cc < 0:
        raise ValueError("engine_cc must be non-negative.")
    if fuel_enum != FuelType.ELECTRIC and engine_cc == 0:
        raise ValueError(
            f"engine_cc must be positive for fuel type '{fuel_enum.value}'."
        )

    age_years = max(0, ref_year - model_year)
    effective_cc = 0 if fuel_enum == FuelType.ELECTRIC else engine_cc

    # Excise tax calculation
    if fuel_enum == FuelType.ELECTRIC and cfg.electric_excise_exempt:
        base_excise_rate = 0.0
        excise_multiplier = 0.0
        excise_gel = 0.0
    else:
        base_excise_rate = _lookup_excise_rate(age_years, cfg.excise_rates_by_age_gel)
        excise_multiplier = 1.0
        if fuel_enum == FuelType.DIESEL:
            excise_multiplier *= cfg.diesel_excise_multiplier
        elif (
            fuel_enum == FuelType.HYBRID
            and age_years <= cfg.hybrid_discount_max_age_years
        ):
            excise_multiplier *= cfg.hybrid_excise_multiplier

        if is_right_hand_drive:
            excise_multiplier *= cfg.right_hand_drive_excise_multiplier

        excise_gel = _round_money(effective_cc * base_excise_rate * excise_multiplier)

    # Import duty calculation
    if fuel_enum == FuelType.ELECTRIC and cfg.electric_import_duty_exempt:
        import_duty_gel = 0.0
    else:
        duty_per_cc = (
            cfg.import_duty_base_per_cc_gel
            + age_years * cfg.import_duty_age_per_cc_gel
        )
        import_duty_gel = _round_money(effective_cc * duty_per_cc)

    service_fee = (
        cfg.default_customs_service_fee_gel
        if customs_service_fee_gel is None
        else customs_service_fee_gel
    )
    if not math.isfinite(service_fee) or service_fee < 0:
        raise ValueError("customs_service_fee_gel must be a non-negative finite number.")

    service_fee_gel = _round_money(service_fee)
    inspection_gel = _round_money(cfg.inspection_fee_gel)
    registration_gel = _round_money(
        cfg.registration_certificate_gel
        + cfg.license_plates_gel
        + cfg.registration_service_fee_gel
    )

    total_gel = _round_money(
        excise_gel + import_duty_gel + service_fee_gel + inspection_gel + registration_gel
    )
    total_usd = _round_money(total_gel / usd_to_gel_rate)

    return GeorgiaCustomsBreakdown(
        model_year=model_year,
        reference_year=ref_year,
        vehicle_age_years=age_years,
        engine_cc=engine_cc,
        fuel_type=fuel_enum,
        is_right_hand_drive=is_right_hand_drive,
        excise_rate_per_cc_gel=base_excise_rate,
        excise_multiplier=_round_money(excise_multiplier),
        excise_gel=excise_gel,
        import_duty_gel=import_duty_gel,
        customs_service_fee_gel=service_fee_gel,
        inspection_fee_gel=inspection_gel,
        registration_gel=registration_gel,
        total_gel=total_gel,
        total_usd=total_usd,
    )
