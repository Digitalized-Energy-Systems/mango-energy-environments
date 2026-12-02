"""The contract every environment in this package fulfils, on top of mango's
:class:`~mango.simulation.environment.Behavior`.

An environment declares what it simulates in :attr:`EnergyBehavior.info` (entity kinds with their
observations and actions, events, KPIs, time model) and lists what agents can bind to with
:meth:`EnergyBehavior.entities`. The declaration is the single source for the documentation
(environment cards) and is checked against the implementation by ``tests/test_contract.py``.
Agents reach the environment only through their :class:`Port`.
"""

from __future__ import annotations

import math
from abc import abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

from mango.simulation.environment import Behavior

__all__ = [
    "UNITS",
    "Quantity",
    "Kind",
    "EnvInfo",
    "Entity",
    "EnergyBehavior",
    "Port",
    "install_agents",
]

#: Allowed :attr:`Quantity.unit` values. ``"1"`` is a dimensionless number, ``"-"`` a non-numeric
#: value (dict, list, identifier, flag).
UNITS = frozenset(
    {
        "MW",
        "Mvar",
        "MWh",
        "kW",
        "kWh",
        "kg/s",
        "kg",
        "pu",
        "%",
        "K",
        "deg",
        "kA",
        "m",
        "m/s",
        "s",
        "h",
        "EUR",
        "EUR/MWh",
        "EUR/kWh",
        "1",
        "-",
    }
)


@dataclass(frozen=True)
class Quantity:
    """An observation, action argument or KPI: unit, meaning and (static) bounds.

    Powers follow the environment's sign convention, stated in :attr:`EnvInfo.conventions`.
    Bounds that depend on the component (e.g. ``[min_p_mw, max_p_mw]``) go into *doc*.
    """

    #: Unit from :data:`UNITS`.
    unit: str
    #: Meaning, in one sentence.
    doc: str
    #: Static lower bound, or ``None``.
    low: float | None = None
    #: Static upper bound, or ``None``.
    high: float | None = None
    #: ``"lower"`` or ``"higher"`` is better; for KPIs only.
    better: str | None = None


@dataclass(frozen=True)
class Kind:
    """One kind of bindable entity: what an agent bound to it can observe and do.

    ``actions`` maps the action name to its argument (``None``: no argument). An entity offers a
    subset of its kind's actions; :meth:`EnergyBehavior.has_action` tells which.
    ``passthrough`` is non-empty when ``observe`` also returns backend values beyond
    ``observations``; it says where they are documented.
    """

    #: What the entity is.
    doc: str
    #: Observation name → :class:`Quantity`.
    observations: Mapping[str, Quantity]
    actions: Mapping[str, Quantity | None] = field(default_factory=dict)
    passthrough: str = ""


@dataclass(frozen=True)
class EnvInfo:
    """Static description of an environment; rendered as its environment card."""

    #: Name of the environment.
    title: str
    #: What it simulates.
    summary: str
    #: What runs the simulation (a solver, a library or plain Python).
    backend: str
    #: What has to be installed beyond the package dependencies.
    requires: str
    #: The time model, what mango's clock means and when the state changes.
    time: str
    #: Sign conventions, units and agent ids.
    conventions: str
    #: Entity kind → :class:`Kind`.
    kinds: Mapping[str, Kind]
    #: Event classes the environment emits.
    events: tuple[type, ...] = ()
    #: KPI name → :class:`Quantity`, with :attr:`Quantity.better` set.
    kpis: Mapping[str, Quantity] = field(default_factory=dict)
    #: Modelling assumptions, one sentence each.
    assumptions: tuple[str, ...] = ()
    #: Observations that belong to no component (a price forecast, the current interval). Every
    #: agent, bound or not, reads them with ``port.observe(name)``; ``port.observe()`` of a bound
    #: agent includes them.
    public: Mapping[str, Quantity] = field(default_factory=dict)


@dataclass(frozen=True)
class Entity:
    """A component an agent can be bound to.

    Bind with ``world.register(agent, suggested_aid=e.aid, **e.bind)``, or use
    :func:`install_agents`.
    """

    #: Agent id of the agent bound to it.
    aid: str
    #: Its kind, a key of :attr:`EnvInfo.kinds`.
    kind: str
    #: Keywords for ``world.register`` that bind an agent to it.
    bind: Mapping[str, Any]


class EnergyBehavior(Behavior):
    """mango :class:`~mango.simulation.environment.Behavior` with the energy-environment contract.

    Agents are bound through ``install`` (called by ``world.register`` with the entity's
    ``bind`` keywords); a call without them, as for every agent mango registers, binds nothing.
    Every installed agent gets its :class:`Port`. For an agent bound to one entity:

    - ``observe(aid)`` returns all observations as a dict (``{}`` if *aid* is unbound),
      ``observe(aid, name)`` one of them;
    - ``act(aid, action, value)`` applies an action; values outside the declared static bounds
      raise :class:`ValueError`;
    - ``observe(aid, name)`` and ``act`` raise :class:`KeyError` for an unbound *aid* or an
      unknown observation or action; a public observation (:attr:`EnvInfo.public`) needs no
      binding;
    - ``has_action(aid, action)`` says whether the action is available.

    Agents call these through their port, without *aid*; the experiment calls them directly.
    """

    #: Static description of the environment.
    info: ClassVar[EnvInfo]

    def install(self, agent, **kwargs) -> None:
        """Give *agent* its :class:`Port`.

        A subclass calls this first, then binds the agent from its keywords.
        """
        port = Port(self, agent.aid)
        agent.port = port
        agent.service_of_type(Port, port)

    @abstractmethod
    def entities(self) -> list[Entity]:
        """Every component an agent can be bound to."""

    @abstractmethod
    def observe(self, agent_id: str, name: str | None = None) -> Any:
        """Observation *name* of *agent_id*, or all of them as a dict (``{}`` if unbound)."""

    @abstractmethod
    def act(self, agent_id: str, action: str, *args: Any, **kwargs: Any) -> None:
        """Apply *action* to the entity *agent_id* is bound to."""

    @abstractmethod
    def has_action(self, agent_id: str, action: str) -> bool:
        """Whether the entity *agent_id* is bound to offers *action*."""

    def kpis(self) -> dict[str, float]:
        """Current values of the KPIs declared in
        :attr:`EnvInfo.kpis <mango_energy_environments.contract.EnvInfo.kpis>`."""
        return {}

    def _check_bounds(self, kind: str, action: str, value: float) -> None:
        try:
            number = math.nan if isinstance(value, str) else float(value)
        except (TypeError, ValueError):
            number = math.nan
        if not math.isfinite(number):
            raise ValueError(
                f"{action}={value!r} is not a number or not finite, for a {kind}"
            )
        q = self.info.kinds[kind].actions[action]
        if q is not None and not (
            (q.low is None or number >= q.low) and (q.high is None or number <= q.high)
        ):
            raise ValueError(
                f"{action}={value} outside [{q.low}, {q.high}] {q.unit} for a {kind}"
            )


class Port:
    """What one agent may use of its environment: the entity it is bound to and the public
    observations.

    Every environment gives each agent registered in its world a port, as ``agent.port`` for
    the agent and ``self.context.service_of_type(Port)`` for its roles. The methods are the
    environment's ``observe``, ``act`` and ``has_action`` for this agent, with the same rules.
    """

    def __init__(self, behavior: EnergyBehavior, aid: str) -> None:
        self._behavior = behavior
        self.aid = aid

    def observe(self, name: str | None = None, *args: Any, **kwargs: Any) -> Any:
        """All observations as a dict (``{}`` if unbound), or the one called *name*."""
        return self._behavior.observe(self.aid, name, *args, **kwargs)

    def act(self, action: str, *args: Any, **kwargs: Any) -> None:
        """Apply *action* to my entity."""
        self._behavior.act(self.aid, action, *args, **kwargs)

    def has_action(self, action: str) -> bool:
        """Whether my entity offers *action*."""
        return self._behavior.has_action(self.aid, action)


def install_agents(world, make_agent: Callable[[Entity], Any]) -> dict[str, Any]:
    """Register one agent per entity of the world's environment.

    *make_agent* returns the agent for an entity, or ``None`` to register no agent for it.
    Returns the registered agents by aid.
    """
    agents = {}
    for e in world.environment.behavior.entities():
        agent = make_agent(e)
        if agent is not None:
            agents[e.aid] = world.register(agent, suggested_aid=e.aid, **e.bind)
    return agents
