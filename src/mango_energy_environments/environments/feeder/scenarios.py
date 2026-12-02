"""Scenarios: ready feeders in one call.

Every function returns a fresh feeder, because devices carry state (e.g. a battery's charge).
"""

from __future__ import annotations

import math

from .behavior import FeederBehavior
from .devices import (
    Battery,
    Electrolyser,
    FlexibleLoad,
    Generator,
    HeatPump,
    Household,
    PVPlant,
)

__all__ = ["LOAD_SHAPE", "pv_profile", "feeder_ring", "flex_feeder", "quadratic_five"]

#: Household load factors for the hours 0 to 23 of a day; multiply by a load in kW.
LOAD_SHAPE = [
    0.50, 0.45, 0.40, 0.40, 0.45, 0.60, 0.90, 1.30, 1.20, 0.90, 0.80, 0.80,
    0.90, 0.80, 0.75, 0.80, 0.95, 1.30, 1.70, 1.80, 1.60, 1.30, 1.00, 0.70,
]  # fmt: skip


def pv_profile(peak, hours=24, dt_h=1.0):
    """PV feed-in in kW, one value per interval of *dt_h* hours over *hours* hours from
    midnight: a sine from 6:00 to 18:00 with *peak* at noon, taken at each interval's start,
    rounded to 0.01 kW."""
    return [
        round(max(0.0, peak * math.sin(math.pi * (j * dt_h - 6) / 12)), 2)
        for j in range(round(hours / dt_h))
    ]


def _per_interval(hourly, dt_h):
    n = round(1 / dt_h)
    if n < 1 or abs(n * dt_h - 1) > 1e-9:
        raise ValueError(f"dt_h must divide one hour (1, 0.5, 0.25, ...), not {dt_h}")
    return [v for v in hourly for _ in range(n)]


def _ring_devices(dt_h):
    average_loads = {
        "house_0": 3.2,
        "house_1": 0.8,
        "house_2": 4.6,
        "house_3": 2.1,
        "house_4": 5.3,
        "house_5": 1.4,
    }
    devices = [
        Household(name, _per_interval([round(load * s, 2) for s in LOAD_SHAPE], dt_h))
        for name, load in average_loads.items()
    ]
    return devices + [
        PVPlant("pv_0", pv_profile(8.0, dt_h=dt_h)),
        PVPlant("pv_2", pv_profile(6.0, dt_h=dt_h)),
        PVPlant("pv_4", pv_profile(7.0, dt_h=dt_h)),
    ]


def _prices(dt_h):
    prices = [0.30] * 24
    prices[11:14] = [0.20, 0.18, 0.21]
    prices[18:21] = [0.40, 0.42, 0.38]
    return _per_interval(prices, dt_h)


def feeder_ring(market=None, dt_h=1.0):
    """Six houses, three with PV and two with a battery. One day in intervals of *dt_h* hours
    (1 divided by a whole number), kW, prices."""
    devices = _ring_devices(dt_h) + [
        Battery("battery_1", capacity=8.0, p_max=3.0, soc=2.0),
        Battery("battery_4", capacity=10.0, p_max=4.0, soc=2.0),
    ]
    prices = _prices(dt_h)
    return FeederBehavior(devices, dt_h, len(prices), prices=prices, market=market)


def flex_feeder(new_devices=True, market=None, dt_h=1.0):
    """Houses, PV, four home batteries and a car with vehicle-to-grid (V2G) and, with
    *new_devices*, a heat pump with a hot-water tank, an electrolyser and a flexible industrial
    load. One day in intervals of *dt_h* hours (1 divided by a whole number), kW, prices."""
    devices = _ring_devices(dt_h) + [
        Battery("battery_0", capacity=10.0, p_max=3.0, soc=9.0, wear=0.04),
        Battery("battery_2", capacity=8.0, p_max=2.5, soc=7.0, wear=0.075),
        Battery("battery_3", capacity=6.0, p_max=2.0, soc=5.0, wear=0.05),
        Battery("battery_5", capacity=12.0, p_max=4.0, soc=6.0, wear=0.10),
        Battery("car_1", capacity=40.0, p_max=7.0, soc=16.0, wear=0.14),
    ]
    prices = _prices(dt_h)
    if new_devices:
        devices += [
            HeatPump(
                "heat_pump", p_max=3.0, cop=3.0, capacity_kwh=20.0, heat_kwh=10.0,
                heat_demand=_per_interval([round(2.0 * s, 2) for s in LOAD_SHAPE], dt_h),
            ),
            Electrolyser(
                "electrolyser", p_min=1.0, p_max=5.0, kwh_per_kg=55.0, storage_kg=2.0,
                h2_kg=1.0, h2_demand=[0.05] * len(prices),
            ),
            FlexibleLoad(
                "flex_load", energy_kwh=20.0, p_max=5.0,
                start=round(8 / dt_h), deadline=round(18 / dt_h) - 1,
            ),
        ]  # fmt: skip
    return FeederBehavior(devices, dt_h, len(prices), prices=prices, market=market)


def quadratic_five(market=None):
    """Five generators with quadratic costs (marginal 0.014 to 0.020 EUR/kWh) and a demand of 50 kW.
    Interval 0 runs at the initial outputs, then the demand drops to 40 kW. No prices."""
    a = [0.00012, 0.00010, 0.00011, 0.00009, 0.00013]
    b = [0.0140, 0.0155, 0.0150, 0.0160, 0.0145]
    initial = [12.0, 6.0, 8.0, 14.0, 10.0]
    devices = []
    for i in range(5):
        generator = Generator(f"gen_{i + 1}", p_max=20.0, b=b[i], a=a[i])
        generator.setpoint = initial[i]
        devices.append(generator)
    devices.append(Household("demand", [50.0, 40.0]))
    return FeederBehavior(devices, dt_h=1.0, steps=2, market=market)
