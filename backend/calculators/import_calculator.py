"""Main vehicle import cost calculator for US auctions -> Georgia.

Design rules:
- Repair costs are always returned in a dedicated ``repair`` block and never
  silently folded into ``landed_total``.
- Every calculation returns low / mid / high total estimates in both USD and GEL.
- All schedules, coefficients, and FX rates are configurable via ``CalculatorConfig``.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from backend.auctions.fees import (
    DEFAULT_AUCTION_SCHEDULES,
    AuctionFeeBreakdown,
    AuctionFeeSchedule,
    AuctionHouse,
    calculate_auction_fees,
)
from backend.calculators.repair import DamageType, estimate_repair_cost
from backend.customs.georgia import (
    DEFAULT_GEORGIA_CUSTOMS_CONFIG,
    FuelType,
    GeorgiaCustomsBreakdown,
    GeorgiaCustomsConfig,
    calculate_georgia_customs,
    normalize_fuel_type,
)
from backend.shipping.rates import (
    DEFAULT_SHIPPING_CONFIG,
    DestinationPort,
    ShippingBreakdown,
    ShippingConfig,
    VehicleSize,
    calculate_shipping_cost,
)

# VERIFY: Replace with live NBG (National Bank of Georgia) USD/GEL rate in production.
DEFAULT_USD_TO_GEL_RATE = 2.70


@dataclass(frozen=True)
class MoneyAmount:
    """Single monetary value represented in both USD and GEL."""

    usd: float
    gel: float

    @classmethod
    def from_usd(cls, usd: float, usd_to_gel_rate: float) -> MoneyAmount:
        """Create a ``MoneyAmount`` by converting USD to GEL."""
        rounded_usd = _round_money(usd)
        return cls(usd=rounded_usd, gel=_round_money(rounded_usd * usd_to_gel_rate))

    @classmethod
    def from_gel(cls, gel: float, usd_to_gel_rate: float) -> MoneyAmount:
        """Create a ``MoneyAmount`` by converting GEL to USD."""
        rounded_gel = _round_money(gel)
        return cls(usd=_round_money(rounded_gel / usd_to_gel_rate), gel=rounded_gel)


@dataclass(frozen=True)
class CostRange:
    """Low / mid / high cost estimate in both USD and GEL."""

    low: MoneyAmount
    mid: MoneyAmount
    high: MoneyAmount


@dataclass(frozen=True)
class RepairEstimate:
    """Separate repair cost estimate block (always isolated from landed cost)."""

    low: MoneyAmount
    mid: MoneyAmount
    high: MoneyAmount
    notes: str = ""
    breakdown: dict[str, Any] | None = None


@dataclass(frozen=True)
class CalculatorConfig:
    """Top-level configurable bundle for all import cost calculators."""

    auction_schedules: dict[AuctionHouse, AuctionFeeSchedule] = field(
        default_factory=lambda: dict(DEFAULT_AUCTION_SCHEDULES)
    )
    shipping_config: ShippingConfig = DEFAULT_SHIPPING_CONFIG
    customs_config: GeorgiaCustomsConfig = DEFAULT_GEORGIA_CUSTOMS_CONFIG
    default_usd_to_gel_rate: float = DEFAULT_USD_TO_GEL_RATE
    default_broker_fee_usd: float = 0.0
    repair_spread_pct: float = 0.20


DEFAULT_CALCULATOR_CONFIG = CalculatorConfig()


@dataclass(frozen=True)
class ImportCalculationRequest:
    """Input parameters for a single US-to-Georgia vehicle import calculation."""

    auction: AuctionHouse | str
    hammer_price_usd: float
    origin_state: str
    model_year: int
    engine_cc: int
    fuel_type: FuelType | str
    destination_port: DestinationPort | str = DestinationPort.POTI
    vehicle_size: VehicleSize | str = VehicleSize.SEDAN
    is_operable: bool = True
    is_clean_title: bool = False
    buyer_profile: str | None = None
    bid_mode: str = "live"
    is_right_hand_drive: bool = False
    is_converted_steering: bool = False
    usd_to_gel_rate: float | None = None
    rate_source: str | None = None
    broker_fee_usd: float | None = None
    storage_fee_usd: float = 0.0
    local_delivery_usd: float | None = None
    repair_low_usd: float | None = None
    repair_mid_usd: float = 0.0
    repair_high_usd: float | None = None
    repair_notes: str = ""
    declaration_year: int | None = None
    make: str | None = None
    damage_type: DamageType | str | None = None
    airbags_deployed: bool = False
    use_damage_estimate: bool = False


@dataclass(frozen=True)
class ImportCalculationResult:
    """Complete itemized import calculation with separate repair and low/mid/high totals."""

    usd_to_gel_rate: float
    hammer_price: MoneyAmount
    auction_fees: AuctionFeeBreakdown
    auction_fees_total: MoneyAmount
    shipping: ShippingBreakdown
    shipping_total: CostRange
    customs: GeorgiaCustomsBreakdown
    customs_total: MoneyAmount
    landed_total: CostRange
    repair: RepairEstimate
    all_in_total: CostRange
    warnings: tuple[str, ...] = ()
    data_sources: tuple[dict[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialize the result into a JSON-compatible dictionary."""
        return _normalize_for_dict(asdict(self))


def _round_money(value: float) -> float:
    return round(value, 2)


def _normalize_for_dict(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _normalize_for_dict(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_normalize_for_dict(item) for item in value]
    if isinstance(value, list):
        return [_normalize_for_dict(item) for item in value]
    return value


def _build_repair_estimate(
    request: ImportCalculationRequest,
    usd_to_gel_rate: float,
    repair_spread_pct: float,
    fuel_type: str,
) -> RepairEstimate:
    breakdown_dict: dict[str, Any] | None = None
    if request.damage_type is not None:
        rb = estimate_repair_cost(
            request.damage_type,
            make=request.make,
            fuel_type=fuel_type,
            airbags_deployed=request.airbags_deployed,
            inoperable=not request.is_operable,
        )
        breakdown_dict = rb.to_dict()
        if request.use_damage_estimate:
            return RepairEstimate(
                low=MoneyAmount.from_usd(rb.low_usd, usd_to_gel_rate),
                mid=MoneyAmount.from_usd(rb.mid_usd, usd_to_gel_rate),
                high=MoneyAmount.from_usd(rb.high_usd, usd_to_gel_rate),
                notes=request.repair_notes,
                breakdown=breakdown_dict,
            )

    mid = request.repair_mid_usd
    if not math.isfinite(mid) or mid < 0:
        raise ValueError("repair_mid_usd must be a non-negative finite number.")
    if not math.isfinite(repair_spread_pct) or repair_spread_pct < 0:
        raise ValueError("repair_spread_pct must be a non-negative finite number.")

    if request.repair_low_usd is None:
        low = 0.0 if mid == 0 else _round_money(max(0.0, mid * (1.0 - repair_spread_pct)))
    else:
        low = request.repair_low_usd

    if request.repair_high_usd is None:
        high = 0.0 if mid == 0 else _round_money(mid * (1.0 + repair_spread_pct))
    else:
        high = request.repair_high_usd

    if not math.isfinite(low) or not math.isfinite(high) or low < 0 or high < 0:
        raise ValueError("Repair estimates must be non-negative finite numbers.")
    if not (low <= mid <= high):
        raise ValueError("Repair estimates must satisfy low <= mid <= high.")

    return RepairEstimate(
        low=MoneyAmount.from_usd(low, usd_to_gel_rate),
        mid=MoneyAmount.from_usd(mid, usd_to_gel_rate),
        high=MoneyAmount.from_usd(high, usd_to_gel_rate),
        notes=request.repair_notes,
        breakdown=breakdown_dict,
    )


def calculate_import_cost(
    request: ImportCalculationRequest,
    *,
    config: CalculatorConfig | None = None,
) -> ImportCalculationResult:
    """Run the full US-auction-to-Georgia import cost calculation."""
    cfg = config if config is not None else DEFAULT_CALCULATOR_CONFIG
    fx_rate = cfg.default_usd_to_gel_rate if request.usd_to_gel_rate is None else request.usd_to_gel_rate
    if not math.isfinite(fx_rate) or fx_rate <= 0:
        raise ValueError("usd_to_gel_rate must be a positive finite number.")

    broker_fee = cfg.default_broker_fee_usd if request.broker_fee_usd is None else request.broker_fee_usd
    fuel_enum = normalize_fuel_type(request.fuel_type)

    auction_fees = calculate_auction_fees(
        auction=request.auction,
        hammer_price_usd=request.hammer_price_usd,
        is_clean_title=request.is_clean_title,
        buyer_profile=request.buyer_profile,
        bid_mode=request.bid_mode,
        broker_fee_usd=broker_fee,
        storage_fee_usd=request.storage_fee_usd,
        schedules=cfg.auction_schedules if cfg is not DEFAULT_CALCULATOR_CONFIG else None,
    )

    shipping = calculate_shipping_cost(
        origin_state=request.origin_state,
        destination_port=request.destination_port,
        vehicle_size=request.vehicle_size,
        is_operable=request.is_operable,
        is_hybrid_or_ev=fuel_enum in (FuelType.HYBRID, FuelType.ELECTRIC),
        local_delivery_usd=request.local_delivery_usd,
        config=cfg.shipping_config,
    )

    customs = calculate_georgia_customs(
        model_year=request.model_year,
        engine_cc=request.engine_cc,
        fuel_type=fuel_enum,
        usd_to_gel_rate=fx_rate,
        is_right_hand_drive=request.is_right_hand_drive,
        is_converted_steering=request.is_converted_steering,
        declaration_year=request.declaration_year,
        config=cfg.customs_config,
    )

    hammer_money = MoneyAmount.from_usd(auction_fees.hammer_price_usd, fx_rate)
    auction_money = MoneyAmount.from_usd(auction_fees.total_usd, fx_rate)
    customs_money = MoneyAmount.from_gel(customs.total_gel, fx_rate)

    shipping_range = CostRange(
        low=MoneyAmount.from_usd(shipping.total_low_usd, fx_rate),
        mid=MoneyAmount.from_usd(shipping.total_mid_usd, fx_rate),
        high=MoneyAmount.from_usd(shipping.total_high_usd, fx_rate),
    )

    base_fixed_usd = auction_fees.hammer_price_usd + auction_fees.total_usd + customs.total_usd
    base_fixed_gel = (
        hammer_money.gel + auction_money.gel + customs_money.gel
    )

    landed_total = CostRange(
        low=MoneyAmount(
            usd=_round_money(base_fixed_usd + shipping.total_low_usd),
            gel=_round_money(base_fixed_gel + shipping_range.low.gel),
        ),
        mid=MoneyAmount(
            usd=_round_money(base_fixed_usd + shipping.total_mid_usd),
            gel=_round_money(base_fixed_gel + shipping_range.mid.gel),
        ),
        high=MoneyAmount(
            usd=_round_money(base_fixed_usd + shipping.total_high_usd),
            gel=_round_money(base_fixed_gel + shipping_range.high.gel),
        ),
    )

    repair = _build_repair_estimate(request, fx_rate, cfg.repair_spread_pct, fuel_enum.value)

    all_in_total = CostRange(
        low=MoneyAmount(
            usd=_round_money(landed_total.low.usd + repair.low.usd),
            gel=_round_money(landed_total.low.gel + repair.low.gel),
        ),
        mid=MoneyAmount(
            usd=_round_money(landed_total.mid.usd + repair.mid.usd),
            gel=_round_money(landed_total.mid.gel + repair.mid.gel),
        ),
        high=MoneyAmount(
            usd=_round_money(landed_total.high.usd + repair.high.usd),
            gel=_round_money(landed_total.high.gel + repair.high.gel),
        ),
    )

    warnings: list[str] = []
    if shipping.is_fallback_state:
        warnings.append(
            f"State '{shipping.origin_state}' uses fallback inland transport rates."
        )

    fx_src = (request.rate_source or "").strip().lower()
    if fx_src == "nbg":
        fx_label, fx_conf = "NBG ოფიციალური API (ცოცხალი)", "live"
    elif fx_src == "custom":
        fx_label, fx_conf = "მომხმარებლის მითითებული კურსი", "official"
    else:
        fx_label, fx_conf = "სარეზერვო კურსი (fallback)", "estimated"

    data_sources = (
        {"key": "fx", "label": "USD/GEL კურსი", "source": fx_label, "confidence": fx_conf},
        {
            "key": "customs",
            "label": "განბაჟება და რეგისტრაცია",
            "source": "RS.ge · 2026 კანონი №1477",
            "confidence": "official",
        },
        {
            "key": "auction",
            "label": "აუქციონის საკომისიო",
            "source": f"{auction_fees.source} ({auction_fees.last_updated})",
            "confidence": "official",
        },
        {
            "key": "shipping",
            "label": "ტრანსპორტირება და პორტი",
            "source": "აშშ–საქართველო საორიენტაციო ტარიფები",
            "confidence": "estimated",
        },
        {
            "key": "repair",
            "label": "რემონტის შეფასება",
            "source": "თბილისის სერვისების საორიენტაციო ფასები",
            "confidence": "estimated",
        },
    )

    return ImportCalculationResult(
        usd_to_gel_rate=fx_rate,
        hammer_price=hammer_money,
        auction_fees=auction_fees,
        auction_fees_total=auction_money,
        shipping=shipping,
        shipping_total=shipping_range,
        customs=customs,
        customs_total=customs_money,
        landed_total=landed_total,
        repair=repair,
        all_in_total=all_in_total,
        warnings=tuple(warnings),
        data_sources=data_sources,
    )
