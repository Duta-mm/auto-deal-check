"""US inland transport, ocean freight (Poti/Batumi), and port fee estimates.

All default shipping figures are configurable placeholders and MUST be verified
with active carrier/consolidator quotes (see ``VERIFY:`` comments below).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class DestinationPort(str, Enum):
    """Supported Georgian Black Sea destination ports."""

    POTI = "poti"
    BATUMI = "batumi"


class USPort(str, Enum):
    """Primary US export ports for vehicle shipping to Georgia."""

    SAVANNAH = "savannah"
    NEW_YORK = "new_york"
    HOUSTON = "houston"
    LOS_ANGELES = "los_angeles"


class VehicleSize(str, Enum):
    """Vehicle body size class affecting container/ocean freight surcharges."""

    SEDAN = "sedan"
    SUV = "suv"
    PICKUP = "pickup"


@dataclass(frozen=True)
class InlandRouteRate:
    """Inland towing rate range from a US state to its assigned exit port (USD)."""

    state: str
    exit_port: USPort
    low_usd: float
    mid_usd: float
    high_usd: float

    def __post_init__(self) -> None:
        if not (0 <= self.low_usd <= self.mid_usd <= self.high_usd):
            raise ValueError(
                f"Inland rates for '{self.state}' must satisfy 0 <= low <= mid <= high."
            )


@dataclass(frozen=True)
class OceanRateRange:
    """Ocean container freight range from a US exit port to Georgia (USD)."""

    low_usd: float
    mid_usd: float
    high_usd: float

    def __post_init__(self) -> None:
        if not (0 <= self.low_usd <= self.mid_usd <= self.high_usd):
            raise ValueError("Ocean rates must satisfy 0 <= low <= mid <= high.")


@dataclass(frozen=True)
class PortAndOtherFees:
    """Fixed port, export documentation, and clearance handling fees (USD)."""

    export_docs_usd: float
    destination_port_fees_usd: float
    customs_broker_usd: float
    local_delivery_usd: float = 0.0

    @property
    def total_usd(self) -> float:
        """Return sum of fixed export, port, broker, and local delivery fees."""
        return _round_money(
            self.export_docs_usd
            + self.destination_port_fees_usd
            + self.customs_broker_usd
            + self.local_delivery_usd
        )


@dataclass(frozen=True)
class ShippingConfig:
    """Configurable US-to-Georgia shipping rate tables and surcharges."""

    inland_rates: dict[str, InlandRouteRate]
    default_inland_rate: InlandRouteRate
    ocean_rates: dict[tuple[USPort, DestinationPort], OceanRateRange]
    vehicle_size_surcharge_usd: dict[VehicleSize, float]
    port_fees: dict[DestinationPort, PortAndOtherFees]
    inoperable_surcharge_usd: float = 150.0
    hybrid_ev_ocean_surcharge_usd: float = 0.0


@dataclass(frozen=True)
class ShippingBreakdown:
    """Detailed shipping cost breakdown with low/mid/high ranges in USD."""

    origin_state: str
    us_exit_port: USPort
    destination_port: DestinationPort
    vehicle_size: VehicleSize
    is_fallback_state: bool
    inland_low_usd: float
    inland_mid_usd: float
    inland_high_usd: float
    ocean_low_usd: float
    ocean_mid_usd: float
    ocean_high_usd: float
    size_surcharge_usd: float
    inoperable_surcharge_usd: float
    hybrid_ev_surcharge_usd: float
    export_docs_usd: float
    destination_port_fees_usd: float
    customs_broker_usd: float
    local_delivery_usd: float
    other_fees_usd: float
    total_low_usd: float
    total_mid_usd: float
    total_high_usd: float


def _route(
    state: str, exit_port: USPort, low: float, mid: float, high: float
) -> InlandRouteRate:
    return InlandRouteRate(state=state, exit_port=exit_port, low_usd=low, mid_usd=mid, high_usd=high)


# VERIFY: Replace estimated inland towing ranges with actual carrier/auction-yard rates
# (rates vary significantly by specific yard/ZIP code, not just state).
_DEFAULT_INLAND_ROUTES: tuple[InlandRouteRate, ...] = (
    # Southeast -> Savannah
    _route("GA", USPort.SAVANNAH, 220, 300, 420),
    _route("SC", USPort.SAVANNAH, 250, 340, 460),
    _route("NC", USPort.SAVANNAH, 320, 420, 560),
    _route("FL", USPort.SAVANNAH, 300, 430, 590),
    _route("AL", USPort.SAVANNAH, 350, 470, 620),
    _route("TN", USPort.SAVANNAH, 380, 500, 650),
    # Northeast / Midwest -> New York / NJ
    _route("NJ", USPort.NEW_YORK, 180, 260, 380),
    _route("NY", USPort.NEW_YORK, 220, 350, 520),
    _route("PA", USPort.NEW_YORK, 250, 360, 500),
    _route("CT", USPort.NEW_YORK, 230, 320, 450),
    _route("MA", USPort.NEW_YORK, 300, 410, 560),
    _route("MD", USPort.NEW_YORK, 270, 370, 500),
    _route("VA", USPort.NEW_YORK, 330, 440, 590),
    _route("OH", USPort.NEW_YORK, 430, 560, 720),
    _route("MI", USPort.NEW_YORK, 480, 620, 790),
    _route("IL", USPort.NEW_YORK, 520, 670, 860),
    _route("IN", USPort.NEW_YORK, 470, 610, 780),
    _route("KY", USPort.NEW_YORK, 460, 590, 760),
    _route("WI", USPort.NEW_YORK, 570, 730, 920),
    _route("MN", USPort.NEW_YORK, 650, 820, 1020),
    # South / Central -> Houston
    _route("TX", USPort.HOUSTON, 240, 380, 560),
    _route("LA", USPort.HOUSTON, 280, 390, 520),
    _route("MS", USPort.HOUSTON, 330, 450, 600),
    _route("OK", USPort.HOUSTON, 390, 520, 680),
    _route("MO", USPort.HOUSTON, 480, 630, 810),
    _route("CO", USPort.HOUSTON, 550, 720, 920),
    # West -> Los Angeles
    _route("CA", USPort.LOS_ANGELES, 220, 360, 560),
    _route("NV", USPort.LOS_ANGELES, 320, 440, 590),
    _route("AZ", USPort.LOS_ANGELES, 330, 460, 620),
    _route("UT", USPort.LOS_ANGELES, 460, 600, 780),
    _route("OR", USPort.LOS_ANGELES, 520, 680, 880),
    _route("WA", USPort.LOS_ANGELES, 580, 760, 980),
)

# VERIFY: Confirm current container consolidation ocean rates to Poti and Batumi.
_DEFAULT_OCEAN_RATES: dict[tuple[USPort, DestinationPort], OceanRateRange] = {
    (USPort.SAVANNAH, DestinationPort.POTI): OceanRateRange(1250, 1450, 1750),
    (USPort.SAVANNAH, DestinationPort.BATUMI): OceanRateRange(1300, 1500, 1800),
    (USPort.NEW_YORK, DestinationPort.POTI): OceanRateRange(1200, 1400, 1700),
    (USPort.NEW_YORK, DestinationPort.BATUMI): OceanRateRange(1250, 1450, 1750),
    (USPort.HOUSTON, DestinationPort.POTI): OceanRateRange(1350, 1550, 1850),
    (USPort.HOUSTON, DestinationPort.BATUMI): OceanRateRange(1400, 1600, 1900),
    (USPort.LOS_ANGELES, DestinationPort.POTI): OceanRateRange(1550, 1800, 2150),
    (USPort.LOS_ANGELES, DestinationPort.BATUMI): OceanRateRange(1600, 1850, 2200),
}

# VERIFY: Confirm US export documentation, Poti/Batumi terminal unloading,
# Georgian customs broker fees, and any optional hybrid/EV container surcharges.
DEFAULT_SHIPPING_CONFIG = ShippingConfig(
    inland_rates={item.state: item for item in _DEFAULT_INLAND_ROUTES},
    default_inland_rate=_route("DEFAULT", USPort.SAVANNAH, 500, 700, 950),
    ocean_rates=_DEFAULT_OCEAN_RATES,
    vehicle_size_surcharge_usd={
        VehicleSize.SEDAN: 0.0,
        VehicleSize.SUV: 150.0,
        VehicleSize.PICKUP: 300.0,
    },
    port_fees={
        DestinationPort.POTI: PortAndOtherFees(
            export_docs_usd=100.0,
            destination_port_fees_usd=120.0,
            customs_broker_usd=100.0,
            local_delivery_usd=0.0,
        ),
        DestinationPort.BATUMI: PortAndOtherFees(
            export_docs_usd=100.0,
            destination_port_fees_usd=140.0,
            customs_broker_usd=100.0,
            local_delivery_usd=0.0,
        ),
    },
    inoperable_surcharge_usd=150.0,
    # VERIFY: Some lines add a battery/hazmat fee for EVs or damaged hybrids.
    hybrid_ev_ocean_surcharge_usd=0.0,
)


def _round_money(value: float) -> float:
    return round(value, 2)


def _validate_non_negative(name: str, value: float) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a non-negative finite number.")


def normalize_destination_port(port: DestinationPort | str) -> DestinationPort:
    """Convert a port enum or string identifier to ``DestinationPort``."""
    if isinstance(port, DestinationPort):
        return port
    if isinstance(port, str):
        cleaned = port.strip().lower()
        try:
            return DestinationPort(cleaned)
        except ValueError as exc:
            raise ValueError(
                f"Unsupported destination port '{port}'. Expected 'poti' or 'batumi'."
            ) from exc
    raise ValueError(f"Unsupported destination port type: {type(port).__name__}.")


def normalize_vehicle_size(size: VehicleSize | str) -> VehicleSize:
    """Convert a size enum or string identifier to ``VehicleSize``."""
    if isinstance(size, VehicleSize):
        return size
    if isinstance(size, str):
        cleaned = size.strip().lower()
        try:
            return VehicleSize(cleaned)
        except ValueError as exc:
            raise ValueError(
                f"Unsupported vehicle size '{size}'. Expected 'sedan', 'suv', or 'pickup'."
            ) from exc
    raise ValueError(f"Unsupported vehicle size type: {type(size).__name__}.")


def calculate_shipping_cost(
    origin_state: str,
    *,
    destination_port: DestinationPort | str = DestinationPort.POTI,
    vehicle_size: VehicleSize | str = VehicleSize.SEDAN,
    is_operable: bool = True,
    is_hybrid_or_ev: bool = False,
    local_delivery_usd: float | None = None,
    config: ShippingConfig | None = None,
) -> ShippingBreakdown:
    """Calculate inland transport, ocean freight, and port fees in USD."""
    if not isinstance(origin_state, str) or not origin_state.strip():
        raise ValueError("origin_state must be a non-empty US state code (e.g. 'GA').")
    state_code = origin_state.strip().upper()

    dest_port = normalize_destination_port(destination_port)
    size_enum = normalize_vehicle_size(vehicle_size)
    cfg = config if config is not None else DEFAULT_SHIPPING_CONFIG

    if state_code in cfg.inland_rates:
        inland = cfg.inland_rates[state_code]
        is_fallback = False
    else:
        inland = cfg.default_inland_rate
        is_fallback = True

    route_key = (inland.exit_port, dest_port)
    if route_key not in cfg.ocean_rates:
        raise ValueError(
            f"No ocean rate configured for {inland.exit_port.value} -> {dest_port.value}."
        )
    ocean = cfg.ocean_rates[route_key]

    if dest_port not in cfg.port_fees:
        raise ValueError(f"No port fee schedule configured for '{dest_port.value}'.")
    port_fee = cfg.port_fees[dest_port]

    resolved_local_delivery = (
        port_fee.local_delivery_usd if local_delivery_usd is None else local_delivery_usd
    )
    _validate_non_negative("local_delivery_usd", resolved_local_delivery)

    size_surcharge = _round_money(cfg.vehicle_size_surcharge_usd.get(size_enum, 0.0))
    inop_surcharge = _round_money(0.0 if is_operable else cfg.inoperable_surcharge_usd)
    hybrid_ev_surcharge = _round_money(
        cfg.hybrid_ev_ocean_surcharge_usd if is_hybrid_or_ev else 0.0
    )

    export_docs = _round_money(port_fee.export_docs_usd)
    dest_port_fees = _round_money(port_fee.destination_port_fees_usd)
    broker_fee = _round_money(port_fee.customs_broker_usd)
    local_delivery = _round_money(resolved_local_delivery)

    other_fees = _round_money(
        size_surcharge
        + inop_surcharge
        + hybrid_ev_surcharge
        + export_docs
        + dest_port_fees
        + broker_fee
        + local_delivery
    )

    total_low = _round_money(inland.low_usd + ocean.low_usd + other_fees)
    total_mid = _round_money(inland.mid_usd + ocean.mid_usd + other_fees)
    total_high = _round_money(inland.high_usd + ocean.high_usd + other_fees)

    return ShippingBreakdown(
        origin_state=state_code,
        us_exit_port=inland.exit_port,
        destination_port=dest_port,
        vehicle_size=size_enum,
        is_fallback_state=is_fallback,
        inland_low_usd=_round_money(inland.low_usd),
        inland_mid_usd=_round_money(inland.mid_usd),
        inland_high_usd=_round_money(inland.high_usd),
        ocean_low_usd=_round_money(ocean.low_usd),
        ocean_mid_usd=_round_money(ocean.mid_usd),
        ocean_high_usd=_round_money(ocean.high_usd),
        size_surcharge_usd=size_surcharge,
        inoperable_surcharge_usd=inop_surcharge,
        hybrid_ev_surcharge_usd=hybrid_ev_surcharge,
        export_docs_usd=export_docs,
        destination_port_fees_usd=dest_port_fees,
        customs_broker_usd=broker_fee,
        local_delivery_usd=local_delivery,
        other_fees_usd=other_fees,
        total_low_usd=total_low,
        total_mid_usd=total_mid,
        total_high_usd=total_high,
    )
