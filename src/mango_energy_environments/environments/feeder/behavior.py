"""A feeder as an environment: devices on one copper plate, settled interval by interval, with
an optional exchange (a market institution, not an optimisation).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from ...contract import EnvInfo, Kind, Quantity
from ..interval import IntervalBehavior, interval_vocabulary
from .devices import Device

__all__ = ["FeederBehavior", "clear_merit_order"]

MARKETS = (None, "uniform", "pay-as-bid")
UNMET = ("unmet_heat_kwh", "unmet_h2_kg", "unmet_flex_kwh")

_OBSERVATIONS, _ACTIONS, _PUBLIC = interval_vocabulary("kW", "EUR/kWh")
_MARKET = {
    "award_kw": Quantity(
        "kW",
        "My net award in the last cleared interval, > 0 = sold (0 if I won nothing or did not "
        "bid). It is paid in full; my ``power`` minus the award is settled at the grid price.",
    ),
    "revenue_eur": Quantity("EUR", "My payments from the exchange so far, < 0 = paid."),
}
_BID = Quantity(
    "-",
    "Offers for the current interval: list of ``(kw, price)``, kw > 0 = sell, < 0 = buy, "
    "price in EUR/kWh; replaces my earlier bid. Only with a market.",
)


def clear_merit_order(bids: dict[str, list[tuple[float, float]]]):
    """Double-sided merit order: sell offers from the cheapest, buy bids from the dearest.

    *bids* maps a bidder to its ``(kw, price)`` pairs, kw > 0 = sell, < 0 = buy. They are matched
    while the buy price covers the sell price; equal prices go to the smaller bidder id first.
    Returns the trades ``[(seller, buyer, kw, sell price)]`` and the clearing price: the price
    of the most expensive accepted sell offer (``None`` if nothing is traded). A buy bid at
    ``math.inf`` is a fixed need, so a one-sided auction for a fixed demand is a special case.
    """
    sells = sorted([p, b, kw] for b, pairs in bids.items() for kw, p in pairs if kw > 0)
    buys = sorted(
        [-p, b, -kw] for b, pairs in bids.items() for kw, p in pairs if kw < 0
    )
    trades, price, i, j = [], None, 0, 0
    while i < len(sells) and j < len(buys) and -buys[j][0] >= sells[i][0]:
        kw = min(sells[i][2], buys[j][2])
        trades.append((sells[i][1], buys[j][1], kw, sells[i][0]))
        price = sells[i][0]
        sells[i][2] -= kw
        buys[j][2] -= kw
        if sells[i][2] <= 1e-9:
            i += 1
        if buys[j][2] <= 1e-9:
            j += 1
    return trades, price


class FeederBehavior(IntervalBehavior):
    """The devices of a scenario on one copper-plate feeder, with an optional exchange.

    The record of a run: ``power`` (device → kW per interval), ``states`` (device → state per
    interval), ``device_cost`` (device → EUR per interval), ``grid_eur`` (device → EUR from the
    grid per interval, < 0 = paid), ``net`` and ``cost`` (per interval), ``trades``
    (``(k, seller, buyer, kw, price)``, kw awarded) and ``revenue`` (device → EUR from the
    exchange so far).

    Parameters
    ----------
    devices:
        Device models (see :mod:`~mango_energy_environments.environments.feeder.devices`);
        their names are the agent ids of
        :meth:`~mango_energy_environments.contract.EnergyBehavior.entities`. Each ``profile``,
        ``heat_demand`` and ``h2_demand`` must cover *steps* intervals and each ``deadline`` lie within them;
        both are checked here and again when the run starts (:class:`ValueError`).
    dt_h:
        Length of one interval in hours.
    steps:
        Number of intervals.
    prices:
        Grid price per interval in EUR/kWh, for import and export, or ``None``.
    market:
        ``None`` (no exchange), ``"uniform"`` (every trade at the clearing price) or
        ``"pay-as-bid"`` (every trade at the seller's offer).
    """

    info = EnvInfo(
        title="Feeder",
        summary=(
            "A feeder of device models (PV, households, generators, "
            "batteries, heat pumps, electrolysers, flexible loads) on one copper plate, "
            "settled interval by interval, with an optional exchange (uniform price or "
            "pay-as-bid)."
        ),
        backend="none (plain Python device models)",
        requires="Nothing beyond the package dependencies.",
        time=(
            "Intervals of ``dt_h``: interval k is settled when mango's clock reaches its end, "
            "with the setpoints and the bids in force at that moment."
        ),
        conventions=(
            "Power > 0 = feed-in (generation, discharging, selling), < 0 = consumption or "
            "charging; kW, kWh. Agent ids are the device "
            "names; bind with ``device=name``. Setpoints are kept by the device within its "
            "own limits."
        ),
        kinds={
            "controllable": Kind(
                "A device that follows a setpoint: generator, battery, heat pump, "
                "electrolyser, flexible load. Without one it follows its default behaviour. "
                "In an interval in which it bid, it runs at its net award.",
                {**_OBSERVATIONS, **_MARKET},
                {**_ACTIONS, "bid": _BID},
            ),
            "uncontrolled": Kind(
                "A device that follows its profile: PV plant, household. Its bids are "
                "financial: it produces or consumes as always.",
                {
                    **_OBSERVATIONS,
                    "forecast_kw": Quantity(
                        "kW", "My power from the current interval on (list)."
                    ),
                    **_MARKET,
                },
                {"bid": _BID},
            ),
        },
        kpis={
            "cost_eur": Quantity(
                "EUR",
                "Operating cost of all devices, incl. the penalties for unmet heat, "
                "hydrogen and flexible energy (sum of the ``cost`` record).",
                better="lower",
            ),
            "storage_eur": Quantity(
                "EUR",
                "Change of the stored energy since the start (battery charge, tank heat / "
                "``cop``, hydrogen times ``kwh_per_kg``) at the mean grid price; 0 without "
                "prices.",
                better="higher",
            ),
            "welfare_eur": Quantity(
                "EUR",
                "Grid exchange at the grid prices (export earns, import pays) plus "
                "``storage_eur`` minus ``cost_eur``. Exchange payments are transfers and "
                "cancel out.",
                better="higher",
            ),
            "max_imbalance_kw": Quantity(
                "kW",
                "Peak exchange with the upstream grid: largest absolute net power of an "
                "interval.",
                better="lower",
            ),
            "imbalance_kwh": Quantity(
                "kWh",
                "Energy exchanged with the upstream grid, import plus export: sum of the "
                "absolute net power times ``dt_h``.",
                better="lower",
            ),
            "unmet_heat_kwh": Quantity(
                "kWh",
                "Heat demand the heat pumps' tanks could not serve.",
                better="lower",
            ),
            "unmet_h2_kg": Quantity(
                "kg",
                "Hydrogen demand the electrolysers' storages could not serve.",
                better="lower",
            ),
            "unmet_flex_kwh": Quantity(
                "kWh",
                "Energy of flexible loads still missing at their deadline.",
                better="lower",
            ),
            "traded_kwh": Quantity(
                "kWh",
                "Energy awarded on the exchange (all of it paid).",
                better="higher",
            ),
            "undelivered_kwh": Quantity(
                "kWh",
                "Awarded energy that its seller did not deliver or its buyer did not take; "
                "a device's shortfall is split pro rata over its trades.",
                better="lower",
            ),
            "trade_price": Quantity(
                "EUR/kWh",
                "Mean price of the awarded energy (under ``uniform`` the energy-weighted "
                "clearing price); ``nan`` if nothing was traded. A transfer: lower "
                "favours buyers, welfare does not change.",
                better="lower",
            ),
        },
        public={
            **_PUBLIC,
            "clearing_price": Quantity(
                "EUR/kWh",
                "Clearing price of the last cleared interval (``None`` without trades).",
            ),
        },
        assumptions=(
            "No grid constraints and no losses; the upstream grid balances every interval.",
            "One grid price for import and export.",
            "Awards are binding for one interval and paid in full; what a device feeds in or "
            "draws beyond its award (all of it without one) is settled with the grid at the "
            "grid price (0 without prices).",
        ),
    )

    def __init__(
        self,
        devices: Sequence[Device],
        dt_h: float = 1.0,
        steps: int = 24,
        prices: Sequence[float] | None = None,
        market: str | None = None,
    ) -> None:
        if market not in MARKETS:
            raise ValueError(f"market must be one of {MARKETS}, not {market!r}")
        self.models = {d.name: d for d in devices}
        if len(self.models) != len(devices):
            raise ValueError("device names must be unique")
        super().__init__(
            {
                d.name: "controllable" if d.controllable else "uncontrolled"
                for d in devices
            },
            dt_h,
            steps,
            prices,
        )
        self.market = market
        self.setpoints = {d.name: d.setpoint for d in devices}
        self.states: dict[str, list[dict]] = {name: [] for name in self.models}
        self.device_cost: dict[str, list[float]] = {name: [] for name in self.models}
        self.grid_eur: dict[str, list[float]] = {name: [] for name in self.models}
        self.trades: list[tuple[int, str, str, float, float]] = []
        self.revenue = dict.fromkeys(self.models, 0.0)
        self.awards: dict[str, float] = {}
        self.clearing_price: float | None = None
        self._bids: dict[str, list[tuple[float, float]]] = {}
        self._undelivered_kwh = 0.0
        self._start()

    def initialize(self, environment, clock) -> None:
        super().initialize(environment, clock)
        self._start()

    def _start(self) -> None:
        # again when the run starts: devices may be changed after construction
        for d in self.models.values():
            for series in ("profile", "heat_demand", "h2_demand"):
                values = getattr(d, series, None)
                if values is not None and len(values) < self.steps:
                    raise ValueError(
                        f"{d.name}: {series} has {len(values)} values for {self.steps} "
                        "intervals"
                    )
            if getattr(d, "deadline", 0) >= self.steps:
                raise ValueError(
                    f"{d.name}: deadline {d.deadline} is after the last interval "
                    f"{self.steps - 1}"
                )
            if not 0 <= getattr(d, "start", 0) <= getattr(d, "deadline", 0):
                raise ValueError(
                    f"{d.name}: needs 0 <= start <= deadline, got start {d.start} and "
                    f"deadline {d.deadline}"
                )
        self._stored_at_start = sum(m.stored_kwh() for m in self.models.values())
        self._residual = [
            -sum(m.forecast(j) for m in self.models.values() if not m.controllable)
            for j in range(self.steps)
        ]

    def has_action(self, agent_id: str, action: str) -> bool:
        return super().has_action(agent_id, action) and (
            action != "bid" or self.market is not None
        )

    def act(self, agent_id: str, action: str, value: Any = None) -> None:
        if action == "bid" and self.market is None:
            raise KeyError(
                "this feeder has no exchange: create it with market='uniform' or 'pay-as-bid'"
            )
        super().act(agent_id, action, value)

    def kpis(self) -> dict[str, float]:
        grid = sum(p * n for p, n in zip(self.prices or [], self.net)) * self.dt_h
        cost = float(sum(self.cost))
        stored = (
            sum(m.stored_kwh() for m in self.models.values()) - self._stored_at_start
        )
        storage = stored * sum(self.prices) / self.steps if self.prices else 0.0
        traded = sum(t[3] for t in self.trades) * self.dt_h
        paid = sum(t[3] * t[4] for t in self.trades) * self.dt_h
        return {
            "cost_eur": cost,
            "storage_eur": float(storage),
            "welfare_eur": grid + storage - cost,
            "max_imbalance_kw": float(max(map(abs, self.net), default=0.0)),
            "imbalance_kwh": sum(map(abs, self.net)) * self.dt_h,
            **{
                u: float(sum(m.state().get(u, 0.0) for m in self.models.values()))
                for u in UNMET
            },
            "traded_kwh": traded,
            "undelivered_kwh": self._undelivered_kwh,
            "trade_price": paid / traded if traded else math.nan,
        }

    def _act(self, device: str, action: str, value: Any) -> None:
        try:
            bids = [(float(kw), float(price)) for kw, price in value]
        except (TypeError, ValueError):
            bids = None
        if bids is None or not all(
            math.isfinite(kw) and not math.isnan(p) and (kw < 0 or math.isfinite(p))
            for kw, p in bids
        ):
            raise ValueError(
                "a bid is a list of (kw, price) pairs with a finite kw and a finite sell "
                f"price (only a buy may be at math.inf), e.g. [(2.0, 0.25)], not {value!r}"
            )
        sells = [p for kw, p in bids if kw > 0]
        buys = [p for kw, p in bids if kw < 0]
        if sells and buys and max(buys) >= min(sells):
            raise ValueError(
                "a bid must not buy at or above its own sell price, it would trade with itself"
            )
        self._bids[device] = bids

    def _settle(self, environment, k: int) -> tuple[dict[str, float], float, float]:
        trades, self.clearing_price = clear_merit_order(self._bids)
        self.awards = dict.fromkeys(self._bids, 0.0)
        self._bids = {}
        for seller, buyer, kw, _ in trades:
            self.awards[seller] += kw
            self.awards[buyer] -= kw
        grid_price = self.prices[k] if self.prices else 0.0
        power, net, cost = {}, 0.0, 0.0
        for name, model in self.models.items():
            model.setpoint = self.awards.get(name, self.setpoints[name])
            power[name] = model.step(k, self.dt_h)
            # a loop, not sum(): sum() is compensated from Python 3.12 on (other rounding)
            net += power[name]
            self.device_cost[name].append(model.cost(power[name], self.dt_h))
            cost += self.device_cost[name][-1]
            self.states[name].append(model.state())
            self.grid_eur[name].append(
                (power[name] - self.awards.get(name, 0.0)) * grid_price * self.dt_h
            )
        delivered = {
            name: 1.0 if abs(award) < 1e-9 else min(1.0, max(0.0, power[name] / award))
            for name, award in self.awards.items()
        }
        for seller, buyer, kw, offer in trades:
            price = self.clearing_price if self.market == "uniform" else offer
            self._undelivered_kwh += (
                kw * (1.0 - min(delivered[seller], delivered[buyer])) * self.dt_h
            )
            self.revenue[seller] += kw * price * self.dt_h
            self.revenue[buyer] -= kw * price * self.dt_h
            self.trades.append((k, seller, buyer, kw, price))
        return power, net, cost

    def _observe(self, device: str | None, name: str) -> Any:
        if name == "residual":
            return self._residual[self.k :]
        if name == "clearing_price":
            return self.clearing_price
        model = self.models[device]
        if name == "params":
            return dict(model.params())
        if name == "state":
            return dict(model.state())
        if name == "forecast_kw":
            return [model.forecast(j) for j in range(self.k, self.steps)]
        if name == "award_kw":
            return self.awards.get(device, 0.0)
        return self.revenue[device]
