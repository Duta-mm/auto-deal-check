"""Copart and IAAI auction fee schedules and calculation logic.

All default fee schedules in this module are configurable estimates and MUST be
verified against the official published Copart and IAAI fee tables before
production use (see ``VERIFY:`` comments below).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class AuctionHouse(str, Enum):
    """Supported US vehicle auction houses."""

    COPART = "copart"
    IAAI = "iaai"


@dataclass(frozen=True)
class FeeTier:
    """Single price bracket for a tiered auction fee.

    Exactly one of ``fixed_fee`` or ``percent_rate`` must be provided.
    ``max_price=None`` represents an open-ended upper bracket.
    """

    max_price: float | None
    fixed_fee: float | None = None
    percent_rate: float | None = None

    def __post_init__(self) -> None:
        if self.max_price is not None and (
            not math.isfinite(self.max_price) or self.max_price <= 0
        ):
            raise ValueError("max_price must be a positive finite number or None.")
        has_fixed = self.fixed_fee is not None
        has_percent = self.percent_rate is not None
        if has_fixed == has_percent:
            raise ValueError("Provide exactly one of fixed_fee or percent_rate.")
        if self.fixed_fee is not None and (
            not math.isfinite(self.fixed_fee) or self.fixed_fee < 0
        ):
            raise ValueError("fixed_fee must be a non-negative finite number.")
        if self.percent_rate is not None and (
            not math.isfinite(self.percent_rate) or self.percent_rate < 0
        ):
            raise ValueError("percent_rate must be a non-negative finite number.")


@dataclass(frozen=True)
class AuctionFeeSchedule:
    """Configurable fee schedule for a single auction house (USD)."""

    name: str
    buyer_fee_tiers: tuple[FeeTier, ...]
    internet_bid_tiers: tuple[FeeTier, ...]
    gate_fee_usd: float
    environmental_fee_usd: float
    title_handling_fee_usd: float
    default_broker_fee_usd: float = 0.0


@dataclass(frozen=True)
class AuctionFeeBreakdown:
    """Itemized auction fee calculation result in USD.

    Note: ``total_usd`` includes auction fees only (excluding ``hammer_price_usd``).
    Use ``total_with_hammer_usd`` for the combined winning bid plus fees.
    """

    auction: AuctionHouse
    hammer_price_usd: float
    buyer_fee_usd: float
    internet_bid_fee_usd: float
    gate_fee_usd: float
    environmental_fee_usd: float
    title_handling_fee_usd: float
    broker_fee_usd: float
    storage_fee_usd: float
    total_usd: float

    @property
    def total_with_hammer_usd(self) -> float:
        """Return winning bid plus all auction fees in USD."""
        return _round_money(self.hammer_price_usd + self.total_usd)


# VERIFY: Confirm Copart buyer fee brackets against the official Copart fee table
# (licensed dealer vs. non-licensed/public, clean vs. salvage title, payment method).
DEFAULT_COPART_SCHEDULE = AuctionFeeSchedule(
    name="Copart",
    buyer_fee_tiers=(
        FeeTier(max_price=49.99, fixed_fee=1.0),
        FeeTier(max_price=99.99, fixed_fee=1.0),
        FeeTier(max_price=199.99, fixed_fee=25.0),
        FeeTier(max_price=299.99, fixed_fee=50.0),
        FeeTier(max_price=399.99, fixed_fee=75.0),
        FeeTier(max_price=499.99, fixed_fee=110.0),
        FeeTier(max_price=599.99, fixed_fee=135.0),
        FeeTier(max_price=699.99, fixed_fee=160.0),
        FeeTier(max_price=799.99, fixed_fee=185.0),
        FeeTier(max_price=999.99, fixed_fee=215.0),
        FeeTier(max_price=1499.99, fixed_fee=275.0),
        FeeTier(max_price=1999.99, fixed_fee=350.0),
        FeeTier(max_price=2499.99, fixed_fee=425.0),
        FeeTier(max_price=2999.99, fixed_fee=475.0),
        FeeTier(max_price=3499.99, fixed_fee=525.0),
        FeeTier(max_price=3999.99, fixed_fee=550.0),
        FeeTier(max_price=4499.99, fixed_fee=575.0),
        FeeTier(max_price=4999.99, fixed_fee=600.0),
        FeeTier(max_price=5999.99, fixed_fee=625.0),
        FeeTier(max_price=7499.99, fixed_fee=675.0),
        FeeTier(max_price=9999.99, fixed_fee=700.0),
        FeeTier(max_price=14999.99, fixed_fee=750.0),
        FeeTier(max_price=None, percent_rate=0.06),
    ),
    # VERIFY: Confirm Copart Virtual Bid (live/pre-bid) fees against official table.
    internet_bid_tiers=(
        FeeTier(max_price=99.99, fixed_fee=0.0),
        FeeTier(max_price=499.99, fixed_fee=39.0),
        FeeTier(max_price=999.99, fixed_fee=49.0),
        FeeTier(max_price=1499.99, fixed_fee=69.0),
        FeeTier(max_price=1999.99, fixed_fee=79.0),
        FeeTier(max_price=3999.99, fixed_fee=89.0),
        FeeTier(max_price=5999.99, fixed_fee=99.0),
        FeeTier(max_price=7999.99, fixed_fee=119.0),
        FeeTier(max_price=None, fixed_fee=129.0),
    ),
    # VERIFY: Confirm Copart gate, environmental, and title pickup/mailing fees.
    gate_fee_usd=79.0,
    environmental_fee_usd=10.0,
    title_handling_fee_usd=20.0,
    default_broker_fee_usd=0.0,
)

# VERIFY: Confirm IAAI buyer fee brackets against the official IAAI fee table
# (standard vs. high-volume buyer, licensed vs. public, payment method).
DEFAULT_IAAI_SCHEDULE = AuctionFeeSchedule(
    name="IAAI",
    buyer_fee_tiers=(
        FeeTier(max_price=99.99, fixed_fee=1.0),
        FeeTier(max_price=199.99, fixed_fee=40.0),
        FeeTier(max_price=299.99, fixed_fee=60.0),
        FeeTier(max_price=399.99, fixed_fee=85.0),
        FeeTier(max_price=499.99, fixed_fee=125.0),
        FeeTier(max_price=599.99, fixed_fee=150.0),
        FeeTier(max_price=699.99, fixed_fee=175.0),
        FeeTier(max_price=999.99, fixed_fee=225.0),
        FeeTier(max_price=1499.99, fixed_fee=300.0),
        FeeTier(max_price=1999.99, fixed_fee=375.0),
        FeeTier(max_price=2999.99, fixed_fee=495.0),
        FeeTier(max_price=3999.99, fixed_fee=565.0),
        FeeTier(max_price=4999.99, fixed_fee=615.0),
        FeeTier(max_price=5999.99, fixed_fee=650.0),
        FeeTier(max_price=7499.99, fixed_fee=700.0),
        FeeTier(max_price=9999.99, fixed_fee=735.0),
        FeeTier(max_price=14999.99, fixed_fee=785.0),
        FeeTier(max_price=None, percent_rate=0.0625),
    ),
    # VERIFY: Confirm IAAI Internet Bid Fee tiers against official table.
    internet_bid_tiers=(
        FeeTier(max_price=99.99, fixed_fee=0.0),
        FeeTier(max_price=499.99, fixed_fee=40.0),
        FeeTier(max_price=999.99, fixed_fee=55.0),
        FeeTier(max_price=1499.99, fixed_fee=75.0),
        FeeTier(max_price=1999.99, fixed_fee=85.0),
        FeeTier(max_price=3999.99, fixed_fee=99.0),
        FeeTier(max_price=5999.99, fixed_fee=109.0),
        FeeTier(max_price=7999.99, fixed_fee=129.0),
        FeeTier(max_price=None, fixed_fee=139.0),
    ),
    # VERIFY: Confirm IAAI service/gate, environmental, and title handling fees.
    gate_fee_usd=95.0,
    environmental_fee_usd=15.0,
    title_handling_fee_usd=20.0,
    default_broker_fee_usd=0.0,
)

DEFAULT_AUCTION_SCHEDULES: dict[AuctionHouse, AuctionFeeSchedule] = {
    AuctionHouse.COPART: DEFAULT_COPART_SCHEDULE,
    AuctionHouse.IAAI: DEFAULT_IAAI_SCHEDULE,
}


def _round_money(value: float) -> float:
    return round(value, 2)


def _validate_positive(name: str, value: float) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number.")


def _validate_non_negative(name: str, value: float) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a non-negative finite number.")


def normalize_auction(auction: AuctionHouse | str) -> AuctionHouse:
    """Convert an auction enum or string identifier to ``AuctionHouse``."""
    if isinstance(auction, AuctionHouse):
        return auction
    if isinstance(auction, str):
        cleaned = auction.strip().lower()
        try:
            return AuctionHouse(cleaned)
        except ValueError as exc:
            raise ValueError(
                f"Unsupported auction house '{auction}'. Expected 'copart' or 'iaai'."
            ) from exc
    raise ValueError(f"Unsupported auction house type: {type(auction).__name__}.")


def lookup_tier_fee(price_usd: float, tiers: tuple[FeeTier, ...]) -> float:
    """Return the fee for ``price_usd`` from an ordered sequence of tiers."""
    _validate_positive("price_usd", price_usd)
    if not tiers:
        raise ValueError("Fee tier list must not be empty.")

    for tier in tiers:
        if tier.max_price is None or price_usd <= tier.max_price:
            if tier.fixed_fee is not None:
                return _round_money(tier.fixed_fee)
            assert tier.percent_rate is not None
            return _round_money(price_usd * tier.percent_rate)

    raise ValueError(
        f"No fee tier matched price ${price_usd:.2f}. Add an open-ended upper tier."
    )


def calculate_auction_fees(
    auction: AuctionHouse | str,
    hammer_price_usd: float,
    *,
    broker_fee_usd: float | None = None,
    storage_fee_usd: float = 0.0,
    schedules: dict[AuctionHouse, AuctionFeeSchedule] | None = None,
) -> AuctionFeeBreakdown:
    """Calculate itemized Copart or IAAI buyer fees in USD."""
    auction_enum = normalize_auction(auction)
    _validate_positive("hammer_price_usd", hammer_price_usd)
    _validate_non_negative("storage_fee_usd", storage_fee_usd)

    active_schedules = schedules if schedules is not None else DEFAULT_AUCTION_SCHEDULES
    if auction_enum not in active_schedules:
        raise ValueError(f"No fee schedule configured for auction '{auction_enum.value}'.")
    schedule = active_schedules[auction_enum]

    resolved_broker_fee = (
        schedule.default_broker_fee_usd if broker_fee_usd is None else broker_fee_usd
    )
    _validate_non_negative("broker_fee_usd", resolved_broker_fee)

    buyer_fee = lookup_tier_fee(hammer_price_usd, schedule.buyer_fee_tiers)
    internet_bid_fee = lookup_tier_fee(hammer_price_usd, schedule.internet_bid_tiers)
    gate_fee = _round_money(schedule.gate_fee_usd)
    env_fee = _round_money(schedule.environmental_fee_usd)
    title_fee = _round_money(schedule.title_handling_fee_usd)
    broker_fee = _round_money(resolved_broker_fee)
    storage_fee = _round_money(storage_fee_usd)

    total = _round_money(
        buyer_fee
        + internet_bid_fee
        + gate_fee
        + env_fee
        + title_fee
        + broker_fee
        + storage_fee
    )

    return AuctionFeeBreakdown(
        auction=auction_enum,
        hammer_price_usd=_round_money(hammer_price_usd),
        buyer_fee_usd=buyer_fee,
        internet_bid_fee_usd=internet_bid_fee,
        gate_fee_usd=gate_fee,
        environmental_fee_usd=env_fee,
        title_handling_fee_usd=title_fee,
        broker_fee_usd=broker_fee,
        storage_fee_usd=storage_fee,
        total_usd=total,
    )
