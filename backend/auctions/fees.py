"""Copart and IAAI auction fee schedules, buyer profiles, and calculation logic (2026)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class AuctionHouse(str, Enum):
    """Supported US vehicle auction houses."""

    COPART = "copart"
    IAAI = "iaai"


class BidMode(str, Enum):
    """Online auction bidding mode affecting internet/virtual bid fee."""

    LIVE = "live"
    PRE_BID = "pre_bid"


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
    """Configurable fee schedule for a single auction house and buyer profile (USD)."""

    name: str
    profile_id: str
    profile_label: str
    source: str
    last_updated: str
    buyer_fee_tiers: tuple[FeeTier, ...]
    internet_bid_tiers: tuple[FeeTier, ...]
    pre_bid_tiers: tuple[FeeTier, ...]
    gate_fee_usd: float
    environmental_fee_usd: float
    title_handling_fee_usd: float
    clean_title_gate_fee_usd: float | None = None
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
    buyer_profile: str = "standard_secured"
    bid_mode: str = "live"
    source: str = ""
    last_updated: str = "2026-12"

    @property
    def total_with_hammer_usd(self) -> float:
        """Return winning bid plus all auction fees in USD."""
        return _round_money(self.hammer_price_usd + self.total_usd)


# 2026 standard buyer fee tiers: Copart (salvage / secured funds) & IAAI (Standard Volume).
DEFAULT_2026_BUYER_FEE_TIERS: tuple[FeeTier, ...] = (
    FeeTier(max_price=49.99, fixed_fee=25.0),
    FeeTier(max_price=99.99, fixed_fee=45.0),
    FeeTier(max_price=199.99, fixed_fee=80.0),
    FeeTier(max_price=299.99, fixed_fee=130.0),
    FeeTier(max_price=349.99, fixed_fee=137.50),
    FeeTier(max_price=399.99, fixed_fee=145.0),
    FeeTier(max_price=449.99, fixed_fee=175.0),
    FeeTier(max_price=499.99, fixed_fee=185.0),
    FeeTier(max_price=549.99, fixed_fee=205.0),
    FeeTier(max_price=599.99, fixed_fee=210.0),
    FeeTier(max_price=699.99, fixed_fee=240.0),
    FeeTier(max_price=799.99, fixed_fee=270.0),
    FeeTier(max_price=899.99, fixed_fee=295.0),
    FeeTier(max_price=999.99, fixed_fee=320.0),
    FeeTier(max_price=1199.99, fixed_fee=375.0),
    FeeTier(max_price=1299.99, fixed_fee=395.0),
    FeeTier(max_price=1399.99, fixed_fee=410.0),
    FeeTier(max_price=1499.99, fixed_fee=430.0),
    FeeTier(max_price=1599.99, fixed_fee=445.0),
    FeeTier(max_price=1699.99, fixed_fee=465.0),
    FeeTier(max_price=1799.99, fixed_fee=485.0),
    FeeTier(max_price=1999.99, fixed_fee=510.0),
    FeeTier(max_price=2399.99, fixed_fee=535.0),
    FeeTier(max_price=2499.99, fixed_fee=570.0),
    FeeTier(max_price=2999.99, fixed_fee=610.0),
    FeeTier(max_price=3499.99, fixed_fee=655.0),
    FeeTier(max_price=3999.99, fixed_fee=705.0),
    FeeTier(max_price=4499.99, fixed_fee=725.0),
    FeeTier(max_price=4999.99, fixed_fee=750.0),
    FeeTier(max_price=5499.99, fixed_fee=775.0),
    FeeTier(max_price=5999.99, fixed_fee=800.0),
    FeeTier(max_price=6499.99, fixed_fee=825.0),
    FeeTier(max_price=6999.99, fixed_fee=845.0),
    FeeTier(max_price=7499.99, fixed_fee=880.0),
    FeeTier(max_price=7999.99, fixed_fee=900.0),
    FeeTier(max_price=8499.99, fixed_fee=925.0),
    FeeTier(max_price=9999.99, fixed_fee=945.0),
    FeeTier(max_price=14999.99, fixed_fee=1000.0),
    FeeTier(max_price=None, percent_rate=0.075),
)

# Copart Unsecured Funds (~15–25% higher than secured; 12.5% above $15,000).
COPART_UNSECURED_BUYER_FEE_TIERS: tuple[FeeTier, ...] = (
    FeeTier(max_price=49.99, fixed_fee=30.0),
    FeeTier(max_price=99.99, fixed_fee=55.0),
    FeeTier(max_price=199.99, fixed_fee=100.0),
    FeeTier(max_price=299.99, fixed_fee=155.0),
    FeeTier(max_price=349.99, fixed_fee=165.0),
    FeeTier(max_price=399.99, fixed_fee=175.0),
    FeeTier(max_price=499.99, fixed_fee=220.0),
    FeeTier(max_price=599.99, fixed_fee=250.0),
    FeeTier(max_price=699.99, fixed_fee=290.0),
    FeeTier(max_price=799.99, fixed_fee=325.0),
    FeeTier(max_price=899.99, fixed_fee=355.0),
    FeeTier(max_price=999.99, fixed_fee=385.0),
    FeeTier(max_price=1199.99, fixed_fee=450.0),
    FeeTier(max_price=1399.99, fixed_fee=495.0),
    FeeTier(max_price=1599.99, fixed_fee=540.0),
    FeeTier(max_price=1799.99, fixed_fee=585.0),
    FeeTier(max_price=1999.99, fixed_fee=615.0),
    FeeTier(max_price=2499.99, fixed_fee=685.0),
    FeeTier(max_price=2999.99, fixed_fee=735.0),
    FeeTier(max_price=3499.99, fixed_fee=790.0),
    FeeTier(max_price=3999.99, fixed_fee=850.0),
    FeeTier(max_price=4499.99, fixed_fee=880.0),
    FeeTier(max_price=4999.99, fixed_fee=910.0),
    FeeTier(max_price=5499.99, fixed_fee=940.0),
    FeeTier(max_price=5999.99, fixed_fee=970.0),
    FeeTier(max_price=6499.99, fixed_fee=1000.0),
    FeeTier(max_price=6999.99, fixed_fee=1025.0),
    FeeTier(max_price=7499.99, fixed_fee=1065.0),
    FeeTier(max_price=7999.99, fixed_fee=1090.0),
    FeeTier(max_price=8499.99, fixed_fee=1120.0),
    FeeTier(max_price=9999.99, fixed_fee=1150.0),
    FeeTier(max_price=14999.99, fixed_fee=1225.0),
    FeeTier(max_price=None, percent_rate=0.125),
)

# IAAI High Volume buyer fee schedule ($0–99.99: $1 ... $12,500–14,999.99: $890, $15,000+: 6.0%).
IAAI_HIGH_VOLUME_BUYER_FEE_TIERS: tuple[FeeTier, ...] = (
    FeeTier(max_price=99.99, fixed_fee=1.0),
    FeeTier(max_price=199.99, fixed_fee=40.0),
    FeeTier(max_price=299.99, fixed_fee=60.0),
    FeeTier(max_price=399.99, fixed_fee=85.0),
    FeeTier(max_price=499.99, fixed_fee=125.0),
    FeeTier(max_price=599.99, fixed_fee=150.0),
    FeeTier(max_price=699.99, fixed_fee=175.0),
    FeeTier(max_price=799.99, fixed_fee=200.0),
    FeeTier(max_price=899.99, fixed_fee=220.0),
    FeeTier(max_price=999.99, fixed_fee=245.0),
    FeeTier(max_price=1199.99, fixed_fee=270.0),
    FeeTier(max_price=1499.99, fixed_fee=315.0),
    FeeTier(max_price=1799.99, fixed_fee=365.0),
    FeeTier(max_price=1999.99, fixed_fee=395.0),
    FeeTier(max_price=2499.99, fixed_fee=440.0),
    FeeTier(max_price=2999.99, fixed_fee=490.0),
    FeeTier(max_price=3499.99, fixed_fee=535.0),
    FeeTier(max_price=3999.99, fixed_fee=575.0),
    FeeTier(max_price=4499.99, fixed_fee=605.0),
    FeeTier(max_price=4999.99, fixed_fee=630.0),
    FeeTier(max_price=5499.99, fixed_fee=655.0),
    FeeTier(max_price=5999.99, fixed_fee=675.0),
    FeeTier(max_price=6499.99, fixed_fee=700.0),
    FeeTier(max_price=6999.99, fixed_fee=720.0),
    FeeTier(max_price=7499.99, fixed_fee=745.0),
    FeeTier(max_price=7999.99, fixed_fee=765.0),
    FeeTier(max_price=8499.99, fixed_fee=785.0),
    FeeTier(max_price=9999.99, fixed_fee=810.0),
    FeeTier(max_price=12499.99, fixed_fee=850.0),
    FeeTier(max_price=14999.99, fixed_fee=890.0),
    FeeTier(max_price=None, percent_rate=0.06),
)

_COPART_LIVE_BID_TIERS: tuple[FeeTier, ...] = (
    FeeTier(max_price=99.99, fixed_fee=0.0),
    FeeTier(max_price=499.99, fixed_fee=50.0),
    FeeTier(max_price=999.99, fixed_fee=65.0),
    FeeTier(max_price=1499.99, fixed_fee=85.0),
    FeeTier(max_price=1999.99, fixed_fee=95.0),
    FeeTier(max_price=3999.99, fixed_fee=110.0),
    FeeTier(max_price=5999.99, fixed_fee=125.0),
    FeeTier(max_price=7999.99, fixed_fee=145.0),
    FeeTier(max_price=None, fixed_fee=160.0),
)

_COPART_PRE_BID_TIERS: tuple[FeeTier, ...] = (
    FeeTier(max_price=99.99, fixed_fee=0.0),
    FeeTier(max_price=499.99, fixed_fee=39.0),
    FeeTier(max_price=999.99, fixed_fee=49.0),
    FeeTier(max_price=1499.99, fixed_fee=65.0),
    FeeTier(max_price=1999.99, fixed_fee=75.0),
    FeeTier(max_price=3999.99, fixed_fee=89.0),
    FeeTier(max_price=5999.99, fixed_fee=105.0),
    FeeTier(max_price=7999.99, fixed_fee=125.0),
    FeeTier(max_price=None, fixed_fee=135.0),
)

_IAAI_LIVE_BID_TIERS: tuple[FeeTier, ...] = (
    FeeTier(max_price=99.99, fixed_fee=0.0),
    FeeTier(max_price=499.99, fixed_fee=40.0),
    FeeTier(max_price=999.99, fixed_fee=55.0),
    FeeTier(max_price=1499.99, fixed_fee=75.0),
    FeeTier(max_price=1999.99, fixed_fee=85.0),
    FeeTier(max_price=3999.99, fixed_fee=99.0),
    FeeTier(max_price=5999.99, fixed_fee=109.0),
    FeeTier(max_price=7999.99, fixed_fee=129.0),
    FeeTier(max_price=None, fixed_fee=139.0),
)

_IAAI_PRE_BID_TIERS: tuple[FeeTier, ...] = (
    FeeTier(max_price=99.99, fixed_fee=0.0),
    FeeTier(max_price=499.99, fixed_fee=29.0),
    FeeTier(max_price=999.99, fixed_fee=45.0),
    FeeTier(max_price=1499.99, fixed_fee=60.0),
    FeeTier(max_price=1999.99, fixed_fee=70.0),
    FeeTier(max_price=3999.99, fixed_fee=85.0),
    FeeTier(max_price=5999.99, fixed_fee=95.0),
    FeeTier(max_price=7999.99, fixed_fee=110.0),
    FeeTier(max_price=None, fixed_fee=120.0),
)

# 2026 Copart schedules
DEFAULT_COPART_SCHEDULE = AuctionFeeSchedule(
    name="Copart",
    profile_id="standard_secured",
    profile_label="Standard (Secured Funds)",
    source="Copart 2026 Buyer Fee Table (Secured Funds)",
    last_updated="2026-12",
    buyer_fee_tiers=DEFAULT_2026_BUYER_FEE_TIERS,
    internet_bid_tiers=_COPART_LIVE_BID_TIERS,
    pre_bid_tiers=_COPART_PRE_BID_TIERS,
    gate_fee_usd=95.0,
    clean_title_gate_fee_usd=79.0,
    environmental_fee_usd=15.0,
    title_handling_fee_usd=20.0,
    default_broker_fee_usd=0.0,
)

COPART_UNSECURED_SCHEDULE = AuctionFeeSchedule(
    name="Copart",
    profile_id="standard_unsecured",
    profile_label="Standard (Unsecured Funds)",
    source="Copart 2026 Buyer Fee Table (Unsecured Funds)",
    last_updated="2026-12",
    buyer_fee_tiers=COPART_UNSECURED_BUYER_FEE_TIERS,
    internet_bid_tiers=_COPART_LIVE_BID_TIERS,
    pre_bid_tiers=_COPART_PRE_BID_TIERS,
    gate_fee_usd=95.0,
    clean_title_gate_fee_usd=79.0,
    environmental_fee_usd=15.0,
    title_handling_fee_usd=20.0,
    default_broker_fee_usd=0.0,
)

# 2026 IAAI schedules
DEFAULT_IAAI_SCHEDULE = AuctionFeeSchedule(
    name="IAAI",
    profile_id="standard_volume",
    profile_label="Standard Volume",
    source="IAAI 2026 Standard Volume Fee Table",
    last_updated="2026-12",
    buyer_fee_tiers=DEFAULT_2026_BUYER_FEE_TIERS,
    internet_bid_tiers=_IAAI_LIVE_BID_TIERS,
    pre_bid_tiers=_IAAI_PRE_BID_TIERS,
    gate_fee_usd=105.0,
    environmental_fee_usd=15.0,
    title_handling_fee_usd=20.0,
    default_broker_fee_usd=0.0,
)

IAAI_HIGH_VOLUME_SCHEDULE = AuctionFeeSchedule(
    name="IAAI",
    profile_id="high_volume",
    profile_label="High Volume",
    source="IAAI 2026 High Volume Fee Table",
    last_updated="2026-12",
    buyer_fee_tiers=IAAI_HIGH_VOLUME_BUYER_FEE_TIERS,
    internet_bid_tiers=_IAAI_LIVE_BID_TIERS,
    pre_bid_tiers=_IAAI_PRE_BID_TIERS,
    gate_fee_usd=105.0,
    environmental_fee_usd=15.0,
    title_handling_fee_usd=20.0,
    default_broker_fee_usd=0.0,
)

DEFAULT_AUCTION_SCHEDULES: dict[AuctionHouse, AuctionFeeSchedule] = {
    AuctionHouse.COPART: DEFAULT_COPART_SCHEDULE,
    AuctionHouse.IAAI: DEFAULT_IAAI_SCHEDULE,
}

AUCTION_PROFILE_SCHEDULES: dict[tuple[AuctionHouse, str], AuctionFeeSchedule] = {
    (AuctionHouse.COPART, "standard_secured"): DEFAULT_COPART_SCHEDULE,
    (AuctionHouse.COPART, "standard_unsecured"): COPART_UNSECURED_SCHEDULE,
    (AuctionHouse.IAAI, "standard_volume"): DEFAULT_IAAI_SCHEDULE,
    (AuctionHouse.IAAI, "high_volume"): IAAI_HIGH_VOLUME_SCHEDULE,
}

DEFAULT_PROFILE_BY_AUCTION: dict[AuctionHouse, str] = {
    AuctionHouse.COPART: "standard_secured",
    AuctionHouse.IAAI: "standard_volume",
}


def get_buyer_profiles_catalog() -> dict[str, list[dict[str, str]]]:
    """Return available buyer fee profiles grouped by auction house."""
    catalog: dict[str, list[dict[str, str]]] = {
        AuctionHouse.COPART.value: [],
        AuctionHouse.IAAI.value: [],
    }
    for (auction, profile_id), schedule in AUCTION_PROFILE_SCHEDULES.items():
        catalog[auction.value].append(
            {
                "value": profile_id,
                "label": schedule.profile_label,
                "source": schedule.source,
                "last_updated": schedule.last_updated,
            }
        )
    return catalog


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


def normalize_bid_mode(bid_mode: BidMode | str) -> str:
    """Normalize and validate ``bid_mode`` ('live' or 'pre_bid')."""
    raw = bid_mode.value if isinstance(bid_mode, BidMode) else str(bid_mode).strip().lower()
    if raw not in ("live", "pre_bid"):
        raise ValueError(f"Unsupported bid_mode '{bid_mode}'. Expected 'live' or 'pre_bid'.")
    return raw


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
    is_clean_title: bool = False,
    buyer_profile: str | None = None,
    bid_mode: BidMode | str = BidMode.LIVE,
    broker_fee_usd: float | None = None,
    storage_fee_usd: float = 0.0,
    schedules: dict[AuctionHouse, AuctionFeeSchedule] | None = None,
) -> AuctionFeeBreakdown:
    """Calculate itemized Copart or IAAI buyer fees in USD."""
    auction_enum = normalize_auction(auction)
    resolved_bid_mode = normalize_bid_mode(bid_mode)
    _validate_positive("hammer_price_usd", hammer_price_usd)
    _validate_non_negative("storage_fee_usd", storage_fee_usd)

    if schedules is not None:
        if auction_enum not in schedules:
            raise ValueError(f"No fee schedule configured for auction '{auction_enum.value}'.")
        schedule = schedules[auction_enum]
        resolved_profile = buyer_profile or schedule.profile_id
    else:
        resolved_profile = (
            (buyer_profile or "").strip().lower()
            or DEFAULT_PROFILE_BY_AUCTION[auction_enum]
        )
        key = (auction_enum, resolved_profile)
        if key not in AUCTION_PROFILE_SCHEDULES:
            raise ValueError(
                f"Unsupported buyer_profile '{resolved_profile}' for '{auction_enum.value}'."
            )
        schedule = AUCTION_PROFILE_SCHEDULES[key]

    resolved_broker_fee = (
        schedule.default_broker_fee_usd if broker_fee_usd is None else broker_fee_usd
    )
    _validate_non_negative("broker_fee_usd", resolved_broker_fee)

    buyer_fee = lookup_tier_fee(hammer_price_usd, schedule.buyer_fee_tiers)
    bid_tiers = (
        schedule.pre_bid_tiers
        if resolved_bid_mode == "pre_bid"
        else schedule.internet_bid_tiers
    )
    internet_bid_fee = lookup_tier_fee(hammer_price_usd, bid_tiers)
    raw_gate_fee = (
        schedule.clean_title_gate_fee_usd
        if is_clean_title and schedule.clean_title_gate_fee_usd is not None
        else schedule.gate_fee_usd
    )
    gate_fee = _round_money(raw_gate_fee)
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
        buyer_profile=resolved_profile,
        bid_mode=resolved_bid_mode,
        source=schedule.source,
        last_updated=schedule.last_updated,
    )
