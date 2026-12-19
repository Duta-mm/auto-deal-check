"""Georgian vehicle customs clearance and registration calculator.

Implements Georgia's 2026 vehicle import tax rules (Law No. 1477, effective
02.04.2026) and RS.ge fixed customs clearance and registration fees.
All rates remain configurable via ``GeorgiaCustomsConfig``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

DEFAULT_DECLARATION_YEAR = 2026


class FuelType(str, Enum):
    """Supported vehicle fuel/powertrain types for Georgian customs rules."""

    PETROL = "petrol"
    DIESEL = "diesel"
    HYBRID = "hybrid"
    ELECTRIC = "electric"


@dataclass(frozen=True)
class GeorgiaCustomsConfig:
    """Configurable coefficients and fixed fees for Georgian customs (GEL).

    Default values reflect Law No. 1477 (effective 02.04.2026) and RS.ge fees.
    """

    default_declaration_year: int = DEFAULT_DECLARATION_YEAR
    # Excise tax (LHD petrol/diesel, GEL per cm³)
    excise_young_max_age_years: int = 6
    excise_young_rate_per_cc_gel: float = 1.50
    excise_old_rate_per_cc_gel: float = 4.50
    # Diesel multiplier relative to standard petrol excise rate
    diesel_excise_multiplier: float = 1.0
    # Hybrid (LHD, age <= 6): 60% discount -> 0.60 GEL/cm³ (0.40 * 1.50)
    hybrid_young_rate_per_cc_gel: float = 0.60
    hybrid_discount_max_age_years: int = 6
    # Right-hand drive or converted steering multiplier (applied to standard rate)
    right_hand_drive_excise_multiplier: float = 3.0
    # Electric vehicle excise (LHD exempt; RHD/converted fixed GEL)
    electric_lhd_excise_gel: float = 0.0
    electric_rhd_excise_gel: float = 3000.0
    # Import duty (non-EV): engine_cc * base_per_cc * (1 + age_multiplier * age)
    import_duty_base_per_cc_gel: float = 0.05
    import_duty_age_multiplier: float = 0.05
    electric_import_duty_exempt: bool = True
    # VAT on passenger vehicle import
    vat_gel: float = 0.0
    # RS.ge fixed customs clearance & registration fees (total 480 GEL)
    customs_clearance_fee_gel: float = 150.0
    declaration_fee_gel: float = 50.0
    inspection_act_fee_gel: float = 20.0
    expert_act_fee_gel: float = 30.0
    transit_plates_fee_gel: float = 50.0
    registration_certificate_gel: float = 100.0
    license_plates_gel: float = 80.0


@dataclass(frozen=True)
class GeorgiaCustomsBreakdown:
    """Itemized Georgian customs clearance and registration result."""

    model_year: int
    declaration_year: int
    vehicle_age_years: int
    engine_cc: int
    fuel_type: FuelType
    is_right_hand_drive: bool
    is_converted_steering: bool
    excise_rate_per_cc_gel: float
    excise_multiplier: float
    excise_gel: float
    import_duty_gel: float
    vat_gel: float
    tax_total_gel: float
    customs_clearance_fee_gel: float
    declaration_fee_gel: float
    inspection_act_fee_gel: float
    expert_act_fee_gel: float
    transit_plates_fee_gel: float
    registration_certificate_gel: float
    license_plates_gel: float
    clearance_fees_total_gel: float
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


def calculate_georgia_customs(
    model_year: int,
    engine_cc: int,
    fuel_type: FuelType | str,
    usd_to_gel_rate: float,
    *,
    is_right_hand_drive: bool = False,
    is_converted_steering: bool = False,
    declaration_year: int | None = None,
    config: GeorgiaCustomsConfig | None = None,
) -> GeorgiaCustomsBreakdown:
    """Calculate Georgian customs taxes and RS.ge clearance fees in GEL and USD."""
    fuel_enum = normalize_fuel_type(fuel_type)
    cfg = config if config is not None else DEFAULT_GEORGIA_CUSTOMS_CONFIG
    decl_year = cfg.default_declaration_year if declaration_year is None else declaration_year

    if not math.isfinite(usd_to_gel_rate) or usd_to_gel_rate <= 0:
        raise ValueError("usd_to_gel_rate must be a positive finite number.")
    if model_year < 1900 or model_year > decl_year + 1:
        raise ValueError(
            f"model_year must be between 1900 and {decl_year + 1} (got {model_year})."
        )
    if engine_cc < 0:
        raise ValueError("engine_cc must be non-negative.")
    if fuel_enum != FuelType.ELECTRIC and engine_cc == 0:
        raise ValueError(
            f"engine_cc must be positive for fuel type '{fuel_enum.value}'."
        )

    age_years = max(0, decl_year - model_year)
    effective_cc = 0 if fuel_enum == FuelType.ELECTRIC else engine_cc
    has_rhd_penalty = is_right_hand_drive or is_converted_steering

    # Excise tax (Law No. 1477, effective 02.04.2026)
    if fuel_enum == FuelType.ELECTRIC:
        base_excise_rate = 0.0
        excise_multiplier = 0.0
        excise_gel = _round_money(
            cfg.electric_rhd_excise_gel if has_rhd_penalty else cfg.electric_lhd_excise_gel
        )
    else:
        standard_rate = (
            cfg.excise_young_rate_per_cc_gel
            if age_years <= cfg.excise_young_max_age_years
            else cfg.excise_old_rate_per_cc_gel
        )
        if has_rhd_penalty:
            # Right-hand drive or converted steering uses standard rate × 3 (no hybrid discount).
            base_excise_rate = standard_rate
            excise_multiplier = cfg.right_hand_drive_excise_multiplier
            if fuel_enum == FuelType.DIESEL:
                excise_multiplier *= cfg.diesel_excise_multiplier
        elif fuel_enum == FuelType.HYBRID:
            base_excise_rate = (
                cfg.hybrid_young_rate_per_cc_gel
                if age_years <= cfg.hybrid_discount_max_age_years
                else cfg.excise_old_rate_per_cc_gel
            )
            excise_multiplier = 1.0
        elif fuel_enum == FuelType.DIESEL:
            base_excise_rate = standard_rate
            excise_multiplier = cfg.diesel_excise_multiplier
        else:
            base_excise_rate = standard_rate
            excise_multiplier = 1.0

        excise_gel = _round_money(effective_cc * base_excise_rate * excise_multiplier)

    # Import duty (non-EV): engine_cc * 0.05 * (1 + 0.05 * age)
    if fuel_enum == FuelType.ELECTRIC and cfg.electric_import_duty_exempt:
        import_duty_gel = 0.0
    else:
        import_duty_gel = _round_money(
            effective_cc
            * cfg.import_duty_base_per_cc_gel
            * (1.0 + cfg.import_duty_age_multiplier * age_years)
        )

    vat_gel = _round_money(cfg.vat_gel)
    tax_total_gel = _round_money(excise_gel + import_duty_gel + vat_gel)

    # RS.ge fixed clearance and registration fees (default sum = 480 GEL)
    clearance_fee = _round_money(cfg.customs_clearance_fee_gel)
    declaration_fee = _round_money(cfg.declaration_fee_gel)
    inspection_fee = _round_money(cfg.inspection_act_fee_gel)
    expert_fee = _round_money(cfg.expert_act_fee_gel)
    transit_fee = _round_money(cfg.transit_plates_fee_gel)
    reg_cert_fee = _round_money(cfg.registration_certificate_gel)
    plates_fee = _round_money(cfg.license_plates_gel)
    clearance_fees_total = _round_money(
        clearance_fee
        + declaration_fee
        + inspection_fee
        + expert_fee
        + transit_fee
        + reg_cert_fee
        + plates_fee
    )

    total_gel = _round_money(tax_total_gel + clearance_fees_total)
    total_usd = _round_money(total_gel / usd_to_gel_rate)

    return GeorgiaCustomsBreakdown(
        model_year=model_year,
        declaration_year=decl_year,
        vehicle_age_years=age_years,
        engine_cc=engine_cc,
        fuel_type=fuel_enum,
        is_right_hand_drive=is_right_hand_drive,
        is_converted_steering=is_converted_steering,
        excise_rate_per_cc_gel=base_excise_rate,
        excise_multiplier=_round_money(excise_multiplier),
        excise_gel=excise_gel,
        import_duty_gel=import_duty_gel,
        vat_gel=vat_gel,
        tax_total_gel=tax_total_gel,
        customs_clearance_fee_gel=clearance_fee,
        declaration_fee_gel=declaration_fee,
        inspection_act_fee_gel=inspection_fee,
        expert_act_fee_gel=expert_fee,
        transit_plates_fee_gel=transit_fee,
        registration_certificate_gel=reg_cert_fee,
        license_plates_gel=plates_fee,
        clearance_fees_total_gel=clearance_fees_total,
        total_gel=total_gel,
        total_usd=total_usd,
    )
