"""Interval time model shared by the environments that settle the world interval by interval.

Interval ``k`` covers the absolute seconds ``[k * dt_s, (k + 1) * dt_s)`` of mango's clock, so
the world needs ``start_time=0`` (the default). When the clock reaches the end of an interval,
the environment settles it with the setpoints in force at that moment, records the result and
moves on to ``k + 1``.

Agents bind to a device by name: ``world.register(agent, suggested_aid=name, device=name)``
(``has_device(name)`` tells whether a name is a device). Every installed agent, bound or not,
senses with ``self.port.observe(name)`` and acts with ``self.port.act(action, value)``; the
public observation ``interval`` lets it act once per interval.
"""

from __future__ import annotations

import warnings
from abc import abstractmethod
from collections.abc import Sequence
from numbers import Real
from typing import Any

from ..contract import EnergyBehavior, Entity, Quantity

__all__ = ["IntervalBehavior", "interval_vocabulary"]


def interval_vocabulary(unit: str, price_unit: str) -> tuple[dict, dict, dict]:
    """The observations, actions and public observations all interval environments share.

    Returns ``(observations, actions, public)`` with powers in *unit* and prices in
    *price_unit*; an environment adds its own entries and may leave out what it cannot offer.
    """
    observations = {
        "power": Quantity(
            unit,
            "Power of my device in the last settled interval, > 0 = feed-in "
            "(``None`` before the first).",
        ),
        "params": Quantity("-", "Private parameters of my device (dict)."),
        "state": Quantity(
            "-", "State of my device after the last settled interval (dict)."
        ),
    }
    actions = {
        "regulate": Quantity(
            unit,
            "Setpoint from now on, > 0 = feed-in; the device keeps to its own limits.",
        ),
        "schedule": Quantity(
            unit,
            "One setpoint per interval, starting with the current one (list); "
            "afterwards the last one stays.",
        ),
    }
    public = {
        "net": Quantity(
            unit,
            "Net power of the last settled interval, > 0 = surplus "
            "(``None`` before the first).",
        ),
        "residual": Quantity(
            unit,
            "Forecast from the current interval on: power the controllable devices "
            "must deliver to balance the others, > 0 = deficit (list).",
        ),
        "prices": Quantity(
            price_unit,
            "Price forecast from the current interval on (list; ``None`` without prices).",
        ),
        "interval": Quantity("1", "The current interval k (``None`` after the last)."),
        "dt_h": Quantity("h", "Length of one interval."),
    }
    return observations, actions, public


class IntervalBehavior(EnergyBehavior):
    """Base of the interval environments: time, binding by device name, setpoints, record.

    A subclass declares ``info``
    (:func:`~mango_energy_environments.environments.interval.interval_vocabulary` gives the
    shared part) and implements ``_settle`` and ``_observe``; actions beyond ``regulate`` and
    ``schedule`` go to ``_act``.

    The record of a run: ``power`` (device name → power per settled interval), ``net`` and
    ``cost`` (one value per settled interval). An instance runs once: after it has settled an
    interval, initialising it in another world raises :class:`RuntimeError`.

    ``regulate`` takes a finite number and ``schedule`` a list of them; anything else (NaN, inf,
    ``None``, a string) raises :class:`ValueError` naming the action.

    Parameters
    ----------
    devices:
        Device name → entity kind. The names are the agent ids of :meth:`entities`.
    dt_h:
        Length of one interval in hours.
    steps:
        Number of intervals.
    prices:
        One price per interval (at least ``steps`` values; later ones are ignored), or ``None``.
    """

    def __init__(
        self,
        devices: dict[str, str],
        dt_h: float,
        steps: int,
        prices: Sequence[float] | None = None,
    ) -> None:
        self.devices = dict(devices)
        self.dt_h = float(dt_h)
        self.dt_s = self.dt_h * 3600.0
        self.steps = int(steps)
        if prices is not None and len(prices) < self.steps:
            raise ValueError(f"{len(prices)} prices for {self.steps} intervals")
        self.prices = (
            None if prices is None else [float(p) for p in prices[: self.steps]]
        )
        self.k = 0
        self.power: dict[str, list[float]] = {name: [] for name in self.devices}
        self.net: list[float] = []
        self.cost: list[float] = []
        # None: no agent has set one yet, the device follows its default behaviour
        self.setpoints: dict[str, float | None] = dict.fromkeys(self.devices)
        self._plans: dict[str, dict[int, float]] = {name: {} for name in self.devices}
        self._device_of: dict[str, str] = {}
        self._agent_on: dict[str, str] = {}
        self._events: list = []

    def has_device(self, name: str) -> bool:
        return name in self.devices

    def install(self, agent, device: str | None = None, **kwargs) -> None:
        """Give *agent* its port; with *device*, bind it to that device."""
        super().install(agent)
        if device is not None:
            if device not in self.devices:
                raise KeyError(f"no device {device!r}")
            other = self._agent_on.setdefault(device, agent.aid)
            if other != agent.aid:
                warnings.warn(
                    f"{device} is already bound to {other!r}; {agent.aid!r} binds it too, "
                    "and the last action of either wins",
                    stacklevel=2,
                )
            self._device_of[agent.aid] = device

    def entities(self) -> list[Entity]:
        return [
            Entity(name, kind, {"device": name}) for name, kind in self.devices.items()
        ]

    def interval_at(self, time_s: float) -> int | None:
        """The interval at simulated time *time_s*, ``None`` after the last."""
        k = int(time_s / self.dt_s + 1e-9)
        return k if k < self.steps else None

    def initialize(self, environment, clock) -> None:
        # resetting k and the record would not reset the devices' state (charge, positions, ...)
        if self.k:
            raise RuntimeError(
                f"{type(self).__name__} has already settled {self.k} intervals; "
                "create a fresh one for a new world"
            )
        for k in range(1, self.steps + 1):
            # orphan future: discrete stepping must land on every interval boundary
            clock.sleep(k * self.dt_s - clock.time)

    def on_step(self, environment, clock, step_size_s: float) -> None:
        # on_step runs before the clock advances to the end of the step
        end = clock.time + step_size_s
        while self.k < self.steps and (self.k + 1) * self.dt_s <= end + 1e-9:
            for name, plan in self._plans.items():
                if self.k in plan:
                    self.setpoints[name] = plan.pop(self.k)
            power, net, cost = self._settle(environment, self.k)
            for name, p in power.items():
                self.power[name].append(p)
            self.net.append(net)
            self.cost.append(cost)
            self.k += 1
            for event in self._events:
                environment.emit_global_event(event)
            self._events.clear()

    def observe(self, agent_id: str, name: str | None = None) -> Any:
        """All observations of my device as a dict (``{}`` if unbound), or the one called *name*.

        Public observations (``info.public``) need no device.
        """
        if name is None:
            if agent_id not in self._device_of:
                return {}
            kind = self.devices[self._device_of[agent_id]]
            names = [*self.info.kinds[kind].observations, *self.info.public]
            return {n: self.observe(agent_id, n) for n in names}
        if name in self.info.public:
            return self._public(name)
        if not any(name in k.observations for k in self.info.kinds.values()):
            raise KeyError(f"{type(self).__name__} has no observation {name!r}")
        device = self._bound(agent_id)
        if name not in self.info.kinds[self.devices[device]].observations:
            raise KeyError(
                f"{device} ({self.devices[device]}) has no observation {name!r}"
            )
        if name == "power":
            return self.power[device][-1] if self.power[device] else None
        return self._observe(device, name)

    def has_action(self, agent_id: str, action: str) -> bool:
        device = self._device_of.get(agent_id)
        return (
            device is not None
            and action in self.info.kinds[self.devices[device]].actions
        )

    def act(self, agent_id: str, action: str, value: Any = None) -> None:
        device = self._bound(agent_id)
        kind = self.devices[device]
        if not self.has_action(agent_id, action):
            raise KeyError(f"{device} ({kind}) has no action {action!r}")
        if action == "schedule":
            try:
                plan = list(value)
            except TypeError:
                raise ValueError(
                    f"schedule takes a list of setpoints, not {value!r}"
                ) from None
            for v in plan:
                self._check_bounds(kind, action, v)
            self._plans[device] = {self.k + i: float(v) for i, v in enumerate(plan)}
            return
        if action == "regulate" or isinstance(value, Real):
            self._check_bounds(kind, action, value)
        if action == "regulate":
            self.setpoints[device] = float(value)
            self._plans[device] = {}
        else:
            self._act(device, action, value)

    def _bound(self, agent_id: str) -> str:
        if agent_id not in self._device_of:
            raise KeyError(f"agent {agent_id!r} is bound to no device")
        return self._device_of[agent_id]

    def _public(self, name: str) -> Any:
        if name == "interval":
            return self.k if self.k < self.steps else None
        if name == "dt_h":
            return self.dt_h
        if name == "net":
            return self.net[-1] if self.net else None
        if name == "prices":
            return None if self.prices is None else self.prices[self.k :]
        return self._observe(None, name)

    @abstractmethod
    def _settle(self, environment, k: int) -> tuple[dict[str, float], float, float]:
        """Settle interval *k* with ``self.setpoints``; return (power per device, net, cost).

        Events appended to ``self._events`` are emitted once interval *k* is recorded."""

    @abstractmethod
    def _observe(self, device: str | None, name: str) -> Any:
        """Observation *name* of *device*; *device* is ``None`` for a public observation."""

    def _act(self, device: str, action: str, value: Any) -> None:
        raise KeyError(f"{device} has no action {action!r}")
