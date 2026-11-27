"""Copper-plate backend: energy moves freely between all components, no physics.

Runs a prepared :class:`~mango_energy_environments.network.Network`. Lines only decide which
components (agents) are connected; the balance is one pool per time step. Agents see their
whole horizon at once and set a whole-horizon schedule.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from ..contract import EnergyBehavior, Entity, EnvInfo, Kind, Quantity
from ..network.model import LOAD, RENEWABLE, STORAGE, THERMAL, Network

__all__ = ["CopperPlateBehavior"]

_OBSERVATIONS = {
    "components": Quantity("-", "Component ids the agent is bound to."),
    "statics": Quantity(
        "-", "``kind``, ``bus``, ``cost`` (c1, c2) and the component params."
    ),
    "p_min": Quantity("MW", "Lower power bound per time step (array)."),
    "p_max": Quantity("MW", "Upper power bound per time step (array)."),
}
_SET_SCHEDULE = Quantity(
    "MW", "Power per time step (array over the horizon), within ``[p_min, p_max]``."
)


class CopperPlateBehavior(EnergyBehavior):
    """Mango environment behavior for copper-plate dispatch: one balance pool per time step."""

    info = EnvInfo(
        title="Copper plate",
        summary=(
            "Runs a prepared Network without physics: energy moves freely between all "
            "components, one balance pool per time step; lines only decide which agents "
            "are connected."
        ),
        backend="none (numpy)",
        requires="Nothing beyond the package dependencies.",
        time=(
            "No dynamics: agents see the whole horizon (``Network.time_index``) at once "
            "and set whole-horizon schedules; mango's clock only drives communication."
        ),
        conventions=(
            "Positive = injection; a load's ``p_max`` is its demand. Agent ids from "
            "``entities()`` are the component ids. A bus agent (``install(agent, bus=b)``) "
            "passes the component id: ``observe(aid, name, cid)``, ``act(aid, action, v, cid)``."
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
                "Storage; negative power = charging. Energy data in ``statics``.",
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
                        "Accepted but ignored by ``balance()``: loads draw ``p_max``.",
                    )
                },
            ),
        },
        kpis={
            "max_abs_imbalance_mw": Quantity(
                "MW",
                "Largest absolute residual of ``balance()`` over the horizon.",
                better="lower",
            ),
        },
        assumptions=(
            "No grid constraints and no losses.",
            "Components without a schedule inject nothing.",
        ),
    )

    def __init__(self, network: Network) -> None:
        self.network = network
        self.schedules: dict[str, np.ndarray] = {}  # component id -> MW per step
        self._components_of: dict[str, list[str]] = {}  # agent id -> its component ids

    def install(self, agent, **kwargs) -> None:
        """Bind *agent* to one component (``id=``) or all components at a bus (``bus=``).

        mango's world.register calls install for every agent; others stay unbound.
        """
        super().install(agent)
        if "id" in kwargs:
            cid = kwargs["id"]
            if cid not in self.network.components:
                raise KeyError(f"unknown component {cid!r}")
            self._components_of[agent.aid] = [cid]
        elif "bus" in kwargs:
            cids = sorted(
                cid
                for cid, c in self.network.components.items()
                if c.bus == kwargs["bus"]
            )
            if not cids:
                raise KeyError(f"no components at bus {kwargs['bus']!r}")
            self._components_of[agent.aid] = cids

    def _component(self, agent_id: str, cid: str | None) -> str:
        """*cid* if it belongs to the agent; None only for a one-component agent."""
        cids = self._components_of[agent_id]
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
        """All observations of the component as a dict (``{}`` if unbound), or the one called *name*."""
        if name is None:
            if agent_id not in self._components_of:
                return {}
            kind = self.network.components[self._component(agent_id, cid)].kind
            return {
                n: self.observe(agent_id, n, cid)
                for n in self.info.kinds[kind].observations
            }
        if name == "components":
            return list(self._components_of[agent_id])
        c = self.network.components[self._component(agent_id, cid)]
        if name == "statics":
            return {"kind": c.kind, "bus": c.bus, "cost": c.cost, **c.params}
        if name == "p_min":
            return c.p_min
        if name in ("p_max", "demand"):
            return c.p_max
        raise KeyError(f"no observation {name!r}")

    def has_action(self, agent_id: str, action: str) -> bool:
        return action == "set_schedule" and agent_id in self._components_of

    def act(self, agent_id: str, action: str, schedule, cid: str | None = None) -> None:
        if action != "set_schedule":
            raise KeyError(f"no action {action!r}")
        schedule = np.asarray(schedule, dtype=float)
        if schedule.shape != (len(self.network.time_index),):
            raise ValueError(
                f"schedule shape {schedule.shape}, expected one value per step"
            )
        self.schedules[self._component(agent_id, cid)] = schedule

    def balance(self) -> np.ndarray:
        """Residual per step: injections − demand (MW). Loads always draw their demand."""
        residual = np.zeros(len(self.network.time_index))
        for cid, c in self.network.components.items():
            if c.kind == LOAD:
                residual -= c.p_max
            elif cid in self.schedules:
                residual += self.schedules[cid]
        return residual

    def kpis(self) -> dict[str, float]:
        return {"max_abs_imbalance_mw": float(np.abs(self.balance()).max(initial=0.0))}
