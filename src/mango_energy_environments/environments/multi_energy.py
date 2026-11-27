"""Coupled power, gas and heat networks (monee), settled interval by interval.

The interval counterpart of the restoration environment: same failures and events, but time
advances in intervals of ``dt_h`` hours and monee solves without Gurobi.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from monee.model.core import Branch, Child, Node

from ..base.monee import create_coupled_net, create_physics_stepper
from ..contract import EnvInfo, Kind, Quantity
from .interval import IntervalBehavior, interval_vocabulary
from .restoration import (
    BranchFailureEvent,
    CustomFailureEvent,
    Failure,
    NodeFailureEvent,
)

__all__ = ["MultiEnergyBehavior", "coupled_scenario"]

CARRIERS = ("power", "heat", "gas")
_CARRIER_OF_GRID = {"PowerGrid": "power", "GasGrid": "gas", "WaterGrid": "heat"}
_COUPLER_CARRIER = {
    "CHP": "gas->power+heat",
    "PowerToHeat": "power->heat",
    "GasToHeat": "gas->heat",
    "PowerToGas": "power->gas",
    "GasToPower": "gas->power",
}
_KIND_OF_MODEL = {
    **dict.fromkeys(("ExtPowerGrid", "ExtHydrGrid"), "grid"),
    **dict.fromkeys(
        (
            "PowerLoad",
            "Sink",
            "HeatLoad",
            "HeatExchangerLoad",
            "PassiveHeatExchangerLoad",
        ),
        "load",
    ),
    **dict.fromkeys(
        (
            "PowerGenerator",
            "VoltageControlledGenerator",
            "GridFormingGenerator",
            "Source",
            "GridFormingSource",
            "HeatGenerator",
            "HeatExchangerGenerator",
            "PassiveHeatExchangerGenerator",
        ),
        "generator",
    ),
    **dict.fromkeys(_COUPLER_CARRIER, "coupler"),
    **dict.fromkeys(
        (
            "PowerLine",
            "Trafo",
            "GenericPowerBranch",
            "GasPipe",
            "WaterPipe",
            "GasCompressor",
        ),
        "branch",
    ),
}
_KWH_PER_KG_TO_MW = 3.6  # kg/s times kWh/kg

_, _, PUBLIC = interval_vocabulary("MW", "EUR/MWh")
_POWER = Quantity(
    "MW",
    "My feed-in in the last settled interval, > 0 = into my carrier (generation, import), "
    "< 0 = consumption; gas counts with its higher heating value. ``None`` before the first "
    "interval and for mass-flow units of a heat network.",
)
_COMMON = {
    "params": Quantity(
        "-",
        "Inputs of my monee model as set on the network (dict, units in the name suffixes).",
    ),
    "state": Quantity(
        "-",
        "Values of my monee model after the last solve (dict; ``None`` before the first).",
    ),
    "carrier": Quantity(
        "-",
        "``power``, ``gas`` or ``heat``; a coupler names its conversion, e.g. "
        "``gas->power+heat``.",
    ),
}
_NODE = {
    "vm_pu": Quantity("pu", "Voltage at my bus (``None`` off the power network)."),
    "pressure_pu": Quantity(
        "pu", "Pressure at my junction (``None`` on the power network)."
    ),
    "t_k": Quantity(
        "K",
        "Temperature at my junction; for a heat consumer its supply side "
        "(``None`` on the power network).",
    ),
}
_REGULATION = Quantity(
    "1",
    "Setpoint in force as a fraction of my rating (monee ``regulation``): the network's own "
    "value until an agent sets one.",
)
_ACTIONS = {
    "regulate": Quantity(
        "1",
        "Setpoint from now on as a fraction of my rating: 1 = full, 0 = off "
        "(for a load: the share of its demand it may draw).",
        0.0,
        1.0,
    ),
    "schedule": Quantity(
        "1",
        "One ``regulate`` fraction per interval, starting with the current one (list); "
        "afterwards the last one stays.",
    ),
}


class MultiEnergyBehavior(IntervalBehavior):
    """Coupled power, gas and heat networks (monee), settled interval by interval.

    Every unit, coupler and switchable branch of the monee network is a device; its agent id
    is the component's monee ``name``, or ``<ModelClass>-<id>`` (branches
    ``<ModelClass>-<from>-<to>``) when the name is missing or not unique.

    At the end of interval ``k`` the environment applies the failures due in ``k``, writes the
    agents' setpoints, solves one :class:`monee.Stepper` step of ``dt_h`` hours (gas linepack
    and thermal dynamics carry over between intervals), records the result and then emits the
    failure events. Agents that react to an event act on interval ``k + 1``.

    The record of a run, one entry per settled interval: ``power`` (device → MW), ``net``
    (MW), ``unserved`` (carrier → MW), ``demand`` (MW, all carriers) and ``heat_deficit``
    (MW). The monee network itself is ``monee_net``.

    Parameters
    ----------
    net:
        The monee network; failures, switching and setpoints change it in place.
    dt_h:
        Length of one interval in hours.
    steps:
        Number of intervals.
    failures:
        :class:`~mango_energy_environments.Failure` s; ``delay_s`` counts from the start and
        the failure happens in the interval containing it. ``branch_ids`` and ``node_ids`` take
        monee ids or names (``"line_4_5"``).
    profiles:
        A :class:`monee.simulation.TimeseriesData` applied with ``ts_index=k`` in interval
        ``k``; drive demand attributes (``p_mw``, ``mass_flow_kgs``, ``q_mw_set``), not
        ``regulation``, which belongs to the agents.
    solver:
        monee solver; ``None`` is monee's default (Ipopt, no licence needed).
    """

    info = EnvInfo(
        title="Multi-energy (monee, intervals)",
        summary=(
            "Coupled power, gas and heat networks after failures, settled interval by interval: "
            "agents switch lines and pipes and regulate loads, generators and couplers "
            "(heat pump, CHP, power-to-gas, gas-to-power)."
        ),
        backend="monee (persistent ``monee.Stepper``, one step per interval)",
        requires="Nothing extra: monee's default solver (Ipopt) needs no licence.",
        time=(
            "Intervals of ``dt_h`` hours. At the end of interval k: the failures due in k, "
            "the setpoints and switch states in force, one monee step over ``dt_h``, the "
            "record, then the failure events."
        ),
        conventions=(
            "Powers in MW, > 0 = feed-in into the device's carrier (generation, import from "
            "an external grid), < 0 = consumption; gas counts with its higher heating value. "
            "``regulate`` is a fraction of the rating. Agent ids are the monee component "
            "names (``tie_line``, ``heat_pump``)."
        ),
        kinds={
            "load": Kind(
                "A consumer: electric load, gas sink, heat consumer (heat exchanger or nodal "
                "heat load) or mass-flow sink of a heat network.",
                {
                    "power": _POWER,
                    "served": Quantity(
                        "1",
                        "Share of my demand served in the last interval: ``regulation``, or 0 "
                        "when I was cut off (``None`` before the first).",
                    ),
                    "regulation": _REGULATION,
                    **_NODE,
                    **_COMMON,
                },
                _ACTIONS,
            ),
            "generator": Kind(
                "A generator, gas source or heat source.",
                {"power": _POWER, "regulation": _REGULATION, **_NODE, **_COMMON},
                _ACTIONS,
            ),
            "grid": Kind(
                "An external grid: the slack of a power or gas network, or the reference of a "
                "heat network, which also covers any heat deficit (see ``heat_deficit_mw``).",
                {
                    "power": Quantity(
                        "MW",
                        "Import into the network in the last interval, > 0 = import "
                        "(``None`` before the first and for a heat reference).",
                    ),
                    **_NODE,
                    **_COMMON,
                },
            ),
            "coupler": Kind(
                "A unit that converts between carriers: heat pump (``PowerToHeat``), CHP, gas "
                "boiler (``GasToHeat``), power-to-gas, gas-to-power.",
                {
                    "power": Quantity(
                        "MW",
                        "Electric feed-in in the last interval: > 0 for a CHP or gas-to-power, "
                        "< 0 for a heat pump or power-to-gas (``None`` before the first).",
                    ),
                    "heat_mw": Quantity(
                        "MW",
                        "Heat fed into the heat network in the last interval "
                        "(``None`` before the first).",
                    ),
                    "regulation": _REGULATION,
                    **_COMMON,
                },
                _ACTIONS,
            ),
            "branch": Kind(
                "A line, transformer, pipe or compressor that can be switched.",
                {
                    "on_off": Quantity(
                        "1", "Switch state in force: 1 closed, 0 open.", 0, 1
                    ),
                    "is_failed": Quantity(
                        "-",
                        "``True`` once a failure took me out; switching cannot restore me.",
                    ),
                    **_COMMON,
                },
                {
                    "switch": Quantity(
                        "1",
                        "1 closes, 0 opens; takes effect at the end of the interval.",
                        0,
                        1,
                    )
                },
            ),
        },
        events=(BranchFailureEvent, NodeFailureEvent, CustomFailureEvent),
        kpis={
            "unserved_power_mwh": Quantity(
                "MWh", "Electric demand not served (cut off or shed).", better="lower"
            ),
            "unserved_heat_mwh": Quantity(
                "MWh", "Heat demand not served (cut off or shed).", better="lower"
            ),
            "unserved_gas_mwh": Quantity(
                "MWh",
                "Gas demand not served (cut off or shed), higher heating value.",
                better="lower",
            ),
            "served_share": Quantity(
                "1",
                "Served share of all demand (all carriers, energy).",
                better="higher",
            ),
            "heat_deficit_mwh": Quantity(
                "MWh",
                "Heat the heat references had to cover because couplers and heat sources "
                "did not.",
                better="lower",
            ),
            "failed_solves": Quantity(
                "1",
                "Intervals whose solve failed (they repeat the last solved state).",
                better="lower",
            ),
        },
        assumptions=(
            "One quasi-static energy flow per interval; inter-step state (linepack, thermal "
            "capacitance) is carried by the monee stepper.",
            "A part of a network without an external grid or grid-forming unit is cut off: "
            "its units stop and its demand is unserved.",
            "A heat reference (water external grid) covers any heat deficit; "
            "``heat_deficit_mw`` shows how much (pipe losses neglected).",
            "A failed solve keeps the last solved state for observations and the record.",
            "Actions take effect at the end of the interval; there is no extra solve per action.",
        ),
        public={
            "interval": PUBLIC["interval"],
            "dt_h": PUBLIC["dt_h"],
            "net": Quantity(
                "MW",
                "Electric exchange with the external power grid(s) in the last interval, "
                "> 0 = export (``None`` before the first).",
            ),
            "failed": Quantity(
                "-", "Names of the branches and nodes that failed so far (list)."
            ),
            "unserved": Quantity(
                "MW",
                "Unserved demand per carrier in the last interval "
                "(dict ``power``/``heat``/``gas``; ``None`` before the first).",
            ),
            "heat_deficit_mw": Quantity(
                "MW",
                "Heat demand not covered by couplers and heat sources in the last interval "
                "(``None`` before the first).",
            ),
        },
    )

    def __init__(
        self,
        net,
        dt_h: float = 0.25,
        steps: int = 12,
        failures: Sequence[Failure] = (),
        profiles=None,
        solver=None,
    ) -> None:
        self.monee_net = net
        units = [
            c
            for c in (*net.childs, *net.branches, *net.compounds)
            if getattr(c, "independent", True)
            and type(c.model).__name__ in _KIND_OF_MODEL
        ]
        names = [c.name for c in units]
        self.components = {
            c.name if c.name and names.count(c.name) == 1 else _default_name(c): c
            for c in units
        }
        super().__init__(
            {
                n: _KIND_OF_MODEL[type(c.model).__name__]
                for n, c in self.components.items()
            },
            dt_h,
            steps,
        )
        self._control_node = {
            n: next(s for s in c.subcomponents if isinstance(s, Node))
            for n, c in self.components.items()
            if self.devices[n] == "coupler" and not isinstance(c, Branch)
        }
        self._failures = sorted(
            (int(f.delay_s / self.dt_s + 1e-9), i, *self._resolve(f), f)
            for i, f in enumerate(failures)
        )
        self._profiles = profiles is not None
        if self._profiles and (profiles.length or 0) < self.steps:
            raise ValueError(
                f"profiles cover {profiles.length} of {self.steps} intervals"
            )
        self._stepper = create_physics_stepper(
            net, solver=solver, timeseries_data=profiles
        )
        self._result = None
        self._last: dict[str, dict[str, Any]] = {}
        self.failed: list[str] = []
        self.failed_solves = 0
        self.unserved: dict[str, list[float]] = {c: [] for c in CARRIERS}
        self.demand: list[float] = []
        self.heat_deficit: list[float] = []

    def act(self, agent_id: str, action: str, value: Any = None) -> None:
        if action == "schedule" and self.has_action(agent_id, action):
            for v in value:
                self._check_bounds(self.devices[self._bound(agent_id)], "regulate", v)
        super().act(agent_id, action, value)

    def _act(self, device: str, action: str, value: Any) -> None:
        if value not in (0, 1):
            raise ValueError(f"switch takes 1 (close) or 0 (open), not {value!r}")
        self.components[device].model.on_off = int(value)

    def kpis(self) -> dict[str, float]:
        unserved = {c: float(sum(v)) * self.dt_h for c, v in self.unserved.items()}
        demand = float(sum(self.demand)) * self.dt_h
        return {
            "unserved_power_mwh": unserved["power"],
            "unserved_heat_mwh": unserved["heat"],
            "unserved_gas_mwh": unserved["gas"],
            "served_share": 1.0 - sum(unserved.values()) / demand if demand else 1.0,
            "heat_deficit_mwh": float(sum(self.heat_deficit)) * self.dt_h,
            "failed_solves": float(self.failed_solves),
        }

    def _resolve(self, failure: Failure) -> tuple[list, list]:
        """The monee branches and nodes *failure* takes out."""

        def branch(b):
            if not isinstance(b, str):
                return self.monee_net.branch_by_id(b)
            if not isinstance(self.components.get(b), Branch):
                raise KeyError(f"failure: {b!r} is no branch of this network")
            return self.components[b]

        def node(n):
            if not isinstance(n, str):
                return self.monee_net.node_by_id(n)
            found = [x for x in self.monee_net.nodes if x.name == n]
            if len(found) != 1:
                raise KeyError(f"failure: no unique node named {n!r}")
            return found[0]

        return [branch(b) for b in failure.branch_ids], [
            node(n) for n in failure.node_ids
        ]

    def _settle(self, environment, k: int) -> tuple[dict[str, float], float, float]:
        events = []
        while self._failures and self._failures[0][0] <= k:
            _, _, branches, nodes, failure = self._failures.pop(0)
            for b in branches:
                b.active = False
                self.failed.append(self._name_of(b))
                events.append(BranchFailureEvent(b.id))
            for n in nodes:
                n.active = False
                self.failed.append(n.name or n.tid)
                events.append(NodeFailureEvent(n.id))
            if failure.custom is not None:
                failure.custom(self.monee_net)
                events.append(CustomFailureEvent(failure.custom_id))
        for name, setpoint in self.setpoints.items():
            if setpoint is not None:
                self.components[name].model.regulation = setpoint
                if name in self._control_node:
                    # monee 2.2 does not pass a compound's regulation on to its control node
                    self._control_node[name].model.regulation = setpoint
        step = self._stepper.step(self.dt_h, ts_index=k if self._profiles else None)
        if step.failed:
            self.failed_solves += 1
        else:
            self._result = step.result.network
        power, net = self._record()
        for event in events:
            environment.emit_global_event(event)
        return power, net, 0.0

    def _record(self) -> tuple[dict[str, float | None], float | None]:
        self._last = {n: self._evaluate(n) for n in self.devices}
        unserved = dict.fromkeys(CARRIERS, 0.0)
        demand = heat_in = heat_out = 0.0
        net = None
        for name, last in self._last.items():
            kind, carrier = self.devices[name], self._carrier(name)
            if kind == "load" and last["demand"] is not None:
                unserved[carrier] += last["demand"] * (1.0 - last["served"])
                demand += last["demand"]
                if carrier == "heat":
                    heat_out -= last["power"]
            elif (
                kind == "generator" and carrier == "heat" and last["power"] is not None
            ):
                heat_in += last["power"]
            elif kind == "coupler" and last["heat_mw"] is not None:
                heat_in += last["heat_mw"]
            elif kind == "grid" and carrier == "power" and last["power"] is not None:
                net = (net or 0.0) - last["power"]
        for carrier, mw in unserved.items():
            self.unserved[carrier].append(mw)
        self.demand.append(demand)
        self.heat_deficit.append(max(0.0, heat_out - heat_in))
        return {n: last.get("power") for n, last in self._last.items()}, net

    def _evaluate(self, name: str) -> dict[str, Any]:
        """power, served, demand and heat_mw of a device in the last solved state."""
        result = dict.fromkeys(("power", "served", "demand", "heat_mw"))
        comp = self._solved(name)
        if comp is None or self.devices[name] == "branch":
            return result
        values = comp.model.values
        out = not comp.active or getattr(comp, "ignored", False)
        if self.devices[name] == "coupler":
            if name in self._control_node:
                values = self._result.node_by_id(
                    self._control_node[name].id
                ).model.values
                el_mw, heat_mw = values.get("el_mw", 0.0), values.get("heat_mw", 0.0)
            else:
                el_mw, heat_mw = values.get("p_from_mw", values.get("p_to_mw")), 0.0
            return result | {
                "power": 0.0 if out else -el_mw,
                "heat_mw": 0.0 if out else -heat_mw,
            }
        served = 0.0 if out else values.get("regulation", 1.0)
        if "q_mw_set" in values:  # heat exchanger: q_mw is the duty reached
            power, demand = -values["q_mw"], abs(values["q_mw_set"])
        else:
            demand = _mw(comp, values)
            power = None if demand is None else -demand * served
        return result | {
            "power": 0.0 if out and power is not None else power,
            "served": served,
            "demand": demand,
        }

    def _observe(self, device: str | None, name: str) -> Any:
        if device is None:
            if name == "failed":
                return list(self.failed)
            if not self.demand:
                return None
            if name == "unserved":
                return {c: v[-1] for c, v in self.unserved.items()}
            return self.heat_deficit[-1]
        comp = self.components[device]
        if name in ("served", "heat_mw"):
            return self._last.get(device, {}).get(name)
        if name == "regulation":
            return comp.model.regulation
        if name == "on_off":
            return int(comp.model.on_off)
        if name == "is_failed":
            return self._name_of(comp) in self.failed
        if name == "carrier":
            return self._carrier(device)
        if name == "params":
            return {
                k: v
                for k, v in vars(comp.model).items()
                if k[0] != "_" and isinstance(v, int | float)
            }
        solved = self._solved(device)
        if solved is None:
            return None
        if name == "state":
            values = dict(solved.model.values)
            if device in self._control_node:
                values |= self._result.node_by_id(
                    self._control_node[device].id
                ).model.values
            return {k: v for k, v in values.items() if isinstance(v, int | float)}
        node_id = solved.node_id if isinstance(solved, Child) else solved.from_node_id
        return self._result.node_by_id(node_id).model.values.get(name)

    def _solved(self, name: str):
        """The device's component in the last solved network, ``None`` before the first."""
        if self._result is None:
            return None
        comp = self.components[name]
        if isinstance(comp, Child):
            return self._result.child_by_id(comp.id)
        if isinstance(comp, Branch):
            return self._result.branch_by_id(comp.id)
        return self._result.compound_by_id(comp.id)

    def _carrier(self, name: str) -> str:
        comp = self.components[name]
        model = type(comp.model).__name__
        if model in _COUPLER_CARRIER:
            return _COUPLER_CARRIER[model]
        return _CARRIER_OF_GRID[type(comp.grid).__name__]

    def _name_of(self, comp) -> str:
        return next((n for n, c in self.components.items() if c is comp), comp.tid)


def _default_name(comp) -> str:
    if isinstance(comp, Branch):
        a, b, key = comp.id
        return f"{type(comp.model).__name__}-{a}-{b}" + (f"-{key}" if key else "")
    return f"{type(comp.model).__name__}-{comp.id}"


def _mw(comp, values) -> float | None:
    """Rated consumption of a unit at full regulation in MW (load sign), ``None`` without one."""
    if "q_mw_heat" in values:
        return values["q_mw_heat"]
    if "p_mw" in values:
        return values["p_mw"]
    hhv = getattr(comp.grid, "higher_heating_value_kwh_per_kg", None)
    if hhv is None or "mass_flow_kgs" not in values:
        return None
    return values["mass_flow_kgs"] * _KWH_PER_KG_TO_MW * hhv


def coupled_scenario(
    fail_at: int | None = 2, dt_h: float = 0.25, steps: int = 8, solver=None
) -> MultiEnergyBehavior:
    """The coupled scenario in one call.

    :func:`~mango_energy_environments.create_coupled_net`, where ``line_4_5`` fails in interval
    *fail_at* (``None``: no failure) and cuts off ``bus_5`` with ``load_5`` and the heat pump;
    closing ``tie_line`` reconnects them.
    """
    failures = (
        []
        if fail_at is None
        else [Failure(fail_at * dt_h * 3600.0, branch_ids=["line_4_5"])]
    )
    return MultiEnergyBehavior(
        create_coupled_net(), dt_h, steps, failures, solver=solver
    )
