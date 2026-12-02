"""Copper-plate backend: energy moves freely between connected components, no physics.

Runs a prepared :class:`~mango_energy_environments.network.Network`. Lines only decide which
components (agents) are connected; each island (connected part of ``connection_graph``) is one
balance pool per time step. Agents see their whole horizon at once and set a whole-horizon
schedule.
"""

from __future__ import annotations

from typing import Any

import networkx as nx
import numpy as np
import pandas as pd

from ..contract import EnergyBehavior, Entity, EnvInfo, Kind, Quantity
from ..network.model import LOAD, RENEWABLE, STORAGE, THERMAL, Network, connection_graph

__all__ = ["CopperPlateBehavior"]

# absorbs float rounding, e.g. a schedule computed as demand − availability
_TOL = 1e-6

_OBSERVATIONS = {
    "components": Quantity("-", "Component ids the agent is bound to."),
    "statics": Quantity(
        "-", "``kind``, ``bus``, ``cost`` (c1, c2) and the component params."
    ),
    "p_min": Quantity("MW", "Lower power bound per time step (array)."),
    "p_max": Quantity("MW", "Upper power bound per time step (array)."),
}
_SET_SCHEDULE = Quantity(
    "MW",
    "Power per time step (array over the horizon), within ``[p_min, p_max]`` (1e-6 MW "
    "tolerance); a wrong length, a non-finite value or a value out of range raises "
    "``ValueError``.",
)


def _step_hours(index: pd.DatetimeIndex) -> float:
    steps = np.unique(np.diff(pd.DatetimeIndex(index).asi8))
    if len(steps) > 1:
        raise ValueError("Network.time_index must be evenly spaced")
    if len(steps):
        return float(steps[0]) / 3.6e12
    return pd.Timedelta(index.freq or "1h") / pd.Timedelta("1h")


class CopperPlateBehavior(EnergyBehavior):
    """Mango environment behavior for copper-plate dispatch: one balance pool per island and
    time step.

    Parameters
    ----------
    network:
        The prepared network; its ``time_index`` must be evenly spaced (else
        :class:`ValueError`).
    """

    info = EnvInfo(
        title="Copper plate",
        summary=(
            "Runs a prepared Network without physics: energy moves freely between connected "
            "components, one balance pool per island and time step; lines only decide which "
            "agents are connected."
        ),
        backend="none (numpy)",
        requires="Nothing beyond the package dependencies.",
        time=(
            "No dynamics: agents see the whole horizon (``time_index``, ``dt_h``) at once "
            "and set whole-horizon schedules; mango's clock only drives communication."
        ),
        conventions=(
            "Positive = injection; a load's ``p_max`` is its demand. Agent ids from "
            "``entities()`` are the component ids. A bus agent "
            "(``world.register(agent, bus=b)``) passes the component id last: "
            "``port.observe(name, cid)``, ``port.act(action, v, cid)``; its "
            "``port.observe()`` returns one dict per component id."
        ),
        kinds={
            THERMAL: Kind(
                "Dispatchable generator.",
                _OBSERVATIONS,
                {"set_schedule": _SET_SCHEDULE},
            ),
            RENEWABLE: Kind(
                "Renewable generator; ``p_max`` is its availability.",
                _OBSERVATIONS,
                {"set_schedule": _SET_SCHEDULE},
            ),
            STORAGE: Kind(
                "Storage; negative power = charging. Energy data in ``statics``: with "
                "``p_nom`` and ``max_hours``, a schedule must keep the stored energy within "
                "0 … ``p_nom · max_hours`` MWh, starting from ``state_of_charge_initial`` "
                "(MWh, default 0) with ``efficiency_store`` and ``efficiency_dispatch`` "
                "(default 1); without them the energy is not limited.",
                _OBSERVATIONS,
                {"set_schedule": _SET_SCHEDULE},
            ),
            LOAD: Kind(
                "Inflexible demand; always draws ``p_max``.",
                {
                    **_OBSERVATIONS,
                    "demand": Quantity("MW", "Demand per time step (= ``p_max``)."),
                },
                {
                    "set_schedule": Quantity(
                        "MW",
                        "Checked like any schedule but ignored by ``balance()``: loads "
                        "draw ``p_max``.",
                    )
                },
            ),
        },
        kpis={
            "max_abs_imbalance_mw": Quantity(
                "MW",
                "Largest absolute residual of ``balance()`` over islands and time steps.",
                better="lower",
            ),
            "shortfall_mwh": Quantity(
                "MWh", "Unserved demand: negative residuals × ``dt_h``.", better="lower"
            ),
            "surplus_mwh": Quantity(
                "MWh",
                "Excess injection: positive residuals × ``dt_h``.",
                better="lower",
            ),
            "cost_eur": Quantity(
                "EUR",
                "Σ (c1·p + c2·p²) · ``dt_h`` over the schedules of generators and storage "
                "(storage: on its net power).",
                better="lower",
            ),
        },
        assumptions=(
            "No grid constraints and no losses within an island; islands (connected parts "
            "of ``connection_graph``) balance separately.",
            "A component without a schedule injects 0, even if its ``p_min`` is positive.",
            "Schedules are checked against ``p_min`` / ``p_max`` and, for storage with "
            "``p_nom`` and ``max_hours``, the stored energy; ramp limits, standing losses "
            "and a cyclic state of charge are not modelled.",
            "``time_index`` must be evenly spaced (else ``ValueError``); a one-step horizon "
            "without ``freq`` counts as one hour.",
        ),
        public={
            "time_index": Quantity(
                "-",
                "Start of every time step (``numpy.datetime64`` array; UTC for a "
                "time-zone-aware index).",
            ),
            "dt_h": Quantity("h", "Length of one time step."),
        },
    )

    def __init__(self, network: Network) -> None:
        self.network = network
        self.dt_h = _step_hours(network.time_index)
        self.schedules: dict[str, np.ndarray] = {}  # component id -> MW per step
        self._components_of: dict[str, list[str]] = {}  # agent id -> its component ids
        self._owner: dict[str, str] = {}  # component id -> agent id
        self._bus_agents: set[str] = set()
        #: Component ids per island, the rows of :meth:`balance`.
        self.islands = sorted(
            sorted(part) for part in nx.connected_components(connection_graph(network))
        )
        self._island_of = {
            cid: i for i, part in enumerate(self.islands) for cid in part
        }

    def install(self, agent, **kwargs) -> None:
        """Bind *agent* to one component (``id=``) or all components at a bus (``bus=``).

        mango's world.register calls install for every agent; others stay unbound. An unknown id
        or bus raises :class:`KeyError`, a component already bound to another agent
        :class:`ValueError`.
        """
        super().install(agent)
        if "id" in kwargs:
            cids = [kwargs["id"]]
            if cids[0] not in self.network.components:
                raise KeyError(f"unknown component {cids[0]!r}")
        elif "bus" in kwargs:
            cids = sorted(
                cid
                for cid, c in self.network.components.items()
                if c.bus == kwargs["bus"]
            )
            if not cids:
                raise KeyError(f"no components at bus {kwargs['bus']!r}")
        else:
            return
        taken = [cid for cid in cids if self._owner.get(cid, agent.aid) != agent.aid]
        if taken:
            raise ValueError(f"components {taken} are bound to another agent")
        self._components_of[agent.aid] = cids
        self._owner.update(dict.fromkeys(cids, agent.aid))
        if "bus" in kwargs:
            self._bus_agents.add(agent.aid)

    def _bound(self, agent_id: str) -> list[str]:
        if agent_id not in self._components_of:
            raise KeyError(f"agent {agent_id!r} is not bound to a component")
        return self._components_of[agent_id]

    def _component(self, agent_id: str, cid: str | None) -> str:
        """*cid* if it belongs to the agent; None only for a one-component agent."""
        cids = self._bound(agent_id)
        if cid is None:
            if len(cids) != 1:
                raise ValueError(f"agent {agent_id!r} owns {cids}, pass a component id")
            return cids[0]
        if cid not in cids:
            raise KeyError(f"component {cid!r} does not belong to agent {agent_id!r}")
        return cid

    def entities(self) -> list[Entity]:
        return [
            Entity(cid, c.kind, {"id": cid})
            for cid, c in self.network.components.items()
        ]

    def observe(
        self, agent_id: str, name: str | None = None, cid: str | None = None
    ) -> Any:
        """All observations of the component as a dict (``{}`` if unbound; one per component
        id for a bus agent without *cid*), or the one called *name*."""
        if name is None:
            cids = self._components_of.get(agent_id, [])
            if not cids:
                return {}
            if cid is None and agent_id in self._bus_agents:
                return {c: self.observe(agent_id, None, c) for c in cids}
            kind = self.network.components[self._component(agent_id, cid)].kind
            names = [*self.info.kinds[kind].observations, *self.info.public]
            return {n: self.observe(agent_id, n, cid) for n in names}
        if name == "time_index":
            return self.network.time_index.values.copy()  # tz-aware: UTC datetime64
        if name == "dt_h":
            return self.dt_h
        if not any(name in k.observations for k in self.info.kinds.values()):
            raise KeyError(f"no observation {name!r}")
        if name == "components":
            return list(self._bound(agent_id))
        c = self.network.components[self._component(agent_id, cid)]
        if name not in self.info.kinds[c.kind].observations:
            raise KeyError(f"no observation {name!r} for a {c.kind}")
        if name == "statics":
            return {"kind": c.kind, "bus": c.bus, "cost": c.cost, **c.params}
        if name == "p_min":
            return c.p_min.copy()
        return c.p_max.copy()  # p_max, or a load's demand

    def has_action(self, agent_id: str, action: str) -> bool:
        return action == "set_schedule" and agent_id in self._components_of

    def act(self, agent_id: str, action: str, schedule, cid: str | None = None) -> None:
        if action != "set_schedule":
            raise KeyError(f"no action {action!r}")
        cid = self._component(agent_id, cid)
        c = self.network.components[cid]
        raw = np.asarray(schedule)
        if raw.dtype.kind not in "biuf":
            raise ValueError(f"schedule of {cid!r} is not a list of numbers")
        schedule = raw.astype(float)
        if schedule.shape != (len(self.network.time_index),):
            raise ValueError(
                f"schedule shape {schedule.shape}, expected one value per step"
            )
        if not np.isfinite(schedule).all():
            raise ValueError(f"schedule of {cid!r} is not finite")
        outside = (schedule < c.p_min - _TOL) | (schedule > c.p_max + _TOL)
        if outside.any():
            t = int(np.argmax(outside))
            raise ValueError(
                f"schedule of {cid!r} at step {t}: {schedule[t]} MW outside "
                f"[{c.p_min[t]}, {c.p_max[t]}]"
            )
        if c.kind == STORAGE:
            self._check_energy(cid, c.params, schedule)
        self.schedules[cid] = schedule

    def _check_energy(self, cid: str, p: dict, schedule: np.ndarray) -> None:
        if "p_nom" not in p or "max_hours" not in p:
            return
        stored = np.where(
            schedule < 0,
            -schedule * p.get("efficiency_store", 1.0),
            -schedule / p.get("efficiency_dispatch", 1.0),
        )
        energy = p.get("state_of_charge_initial", 0.0) + np.cumsum(stored) * self.dt_h
        e_max = p["p_nom"] * p["max_hours"]
        if energy.min() < -_TOL or energy.max() > e_max + _TOL:
            raise ValueError(
                f"schedule of storage {cid!r} takes its energy to "
                f"{energy.min():g} … {energy.max():g} MWh, outside 0 … {e_max:g}"
            )

    def balance(self) -> np.ndarray:
        """Residual per island and step, injections − demand (MW), shape
        ``(len(islands), steps)``; row *i* belongs to ``islands[i]``. Loads always draw their
        demand."""
        residual = np.zeros((len(self.islands), len(self.network.time_index)))
        for cid, c in self.network.components.items():
            row = residual[self._island_of[cid]]
            if c.kind == LOAD:
                row -= c.p_max
            elif cid in self.schedules:
                row += self.schedules[cid]
        return residual

    def kpis(self) -> dict[str, float]:
        residual = self.balance()
        cost = 0.0
        for cid, s in self.schedules.items():
            c = self.network.components[cid]
            if c.kind != LOAD:
                cost += float(np.sum(c.cost[0] * s + c.cost[1] * s**2))
        return {
            "max_abs_imbalance_mw": float(np.abs(residual).max(initial=0.0)),
            "shortfall_mwh": float(np.clip(-residual, 0, None).sum() * self.dt_h),
            "surplus_mwh": float(np.clip(residual, 0, None).sum() * self.dt_h),
            "cost_eur": float(cost * self.dt_h),
        }
