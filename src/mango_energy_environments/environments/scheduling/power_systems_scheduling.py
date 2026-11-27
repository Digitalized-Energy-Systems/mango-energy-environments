"""Power systems scheduling environment.

Uses **pandapower** as the power system data model.
"""

from __future__ import annotations

import heapq
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pandas as pd
from mango.simulation.environment import Environment
from mango.util.clock import Clock

from ...contract import EnergyBehavior, Entity, EnvInfo, Kind, Quantity
from ...network.model import LOAD, RENEWABLE, STORAGE, THERMAL

logger = logging.getLogger(__name__)

__all__ = [
    "PowerUpdateInfo",
    "PowerSystemsBehavior",
    "calculate_initial_time",
    "get_possible_components",
    "get_components_by_type",
]

_COL_P_MW = "p_mw"
_COL_MAX_P_MW = "max_p_mw"
_COL_MIN_P_MW = "min_p_mw"
_COL_IN_SERVICE = "in_service"


@dataclass(frozen=True)
class PowerUpdateInfo:
    """Emitted to an agent's event stream whenever its power value changes.

    Carries no payload; the agent re-reads its observer to get the new value.
    """


@dataclass(frozen=True)
class ComponentRef:
    """Identifies a single component in a pandapower network.

    Parameters
    ----------
    element_type:
        One of ``"gen"``, ``"sgen"``, ``"load"``, ``"storage"``.
    index:
        The integer row index in the corresponding DataFrame.
    """

    element_type: str
    index: int

    def __iter__(self):
        yield self.element_type
        yield self.index


_STATICS = Quantity("-", "The component's row of the pandapower table, as a dict.")
_P_MAX = Quantity(
    "MW", "Current maximum active power ``max_p_mw`` (replayed timeseries)."
)
_P = Quantity("MW", "Active power setpoint ``p_mw``.")
_SET_P = Quantity(
    "MW", "Active power setpoint ``p_mw``, within ``[min_p_mw, max_p_mw]``."
)


class PowerSystemsBehavior(EnergyBehavior):
    """Mango environment behavior for power-systems scheduling and dispatch.

    Manages a pandapower network, wires up per-agent observers and actions,
    and replays timeseries data as the simulation progresses.

    Parameters
    ----------
    net:
        A pandapower net containing buses, generators, loads, and
        (optionally) storage units.
    timeseries:
        Mapping of :class:`ComponentRef` (or ``(element_type, index)`` tuples)
        to :class:`pandas.Series` with a :class:`pandas.DatetimeIndex`.
        Each value is written to ``max_p_mw`` at its timestamp; for renewables
        it is per-unit of the initial ``max_p_mw``.
    relevant_types:
        Element types to manage.  Defaults to all four standard types.
    start_datetime:
        Reference point for converting timeseries timestamps to simulation
        seconds.  Defaults to the earliest timestamp found in *timeseries*.
        If *timeseries* is empty, defaults to :meth:`datetime.datetime.now`.
    """

    info = EnvInfo(
        title="Power systems scheduling (pandapower)",
        summary=(
            "Scheduling and dispatch on a pandapower network: agents set active power "
            "setpoints while generator limits and demand follow replayed timeseries."
        ),
        backend="pandapower (data model only, no power flow is run)",
        requires="Nothing beyond the package dependencies.",
        time=(
            "Simulated seconds since ``start_datetime``. Each timeseries point is applied "
            "to ``max_p_mw`` at its time, whether or not an agent is bound to the component, "
            "and announced to the bound agent with ``PowerUpdateInfo``."
        ),
        conventions=(
            "pandapower: generators and loads positive, storage positive = charging. "
            "Agent ids from ``entities()``: ``<element_type>-<index>``."
        ),
        kinds={
            kind: Kind(
                doc,
                {"statics": _STATICS, "max_active_power": _P_MAX, "active_power": _P},
                {} if kind == LOAD else {"regulate": _SET_P},
            )
            for kind, doc in (
                (THERMAL, "Thermal generator (``net.gen``)."),
                (
                    RENEWABLE,
                    "Static / renewable generator (``net.sgen``); its timeseries values "
                    "are per-unit of the initial ``max_p_mw``.",
                ),
                (LOAD, "Load (``net.load``); its timeseries is the demand in MW."),
                (STORAGE, "Storage (``net.storage``)."),
            )
        },
        events=(PowerUpdateInfo,),
        assumptions=("No power flow: lines and voltages are not evaluated.",),
    )

    def __init__(
        self,
        net,
        timeseries: dict[ComponentRef | tuple, pd.Series] | None = None,
        relevant_types: list[str] | None = None,
        start_datetime: datetime | None = None,
    ) -> None:
        self._net = net
        self._timeseries: dict[ComponentRef, pd.Series] = {
            (k if isinstance(k, ComponentRef) else ComponentRef(*k)): v
            for k, v in (timeseries or {}).items()
        }
        self._relevant_types: list[str] = relevant_types or [
            THERMAL,
            RENEWABLE,
            LOAD,
            STORAGE,
        ]

        if start_datetime is not None:
            self._start_dt: datetime = start_datetime
        elif self._timeseries:
            self._start_dt = self._earliest_timestamp()
        else:
            self._start_dt = datetime.now(UTC).replace(tzinfo=None)

        # aid -> {obs_name: Callable[[], Any]}
        self._observers: dict[str, dict[str, Callable[[], Any]]] = {}
        # aid -> {action_name: Callable}
        self._actions: dict[str, dict[str, Callable]] = {}
        self._ref_to_aid: dict[ComponentRef, str] = {}
        # renewable max_p_mw before the first replay update
        self._nominal: dict[ComponentRef, float] = {}
        self._agenda: list[tuple[float, int, ComponentRef, float]] = []

    @property
    def net(self):
        return self._net

    @property
    def start_datetime(self) -> datetime:
        return self._start_dt

    def initialize(self, environment: Environment, clock: Clock) -> None:
        """Put every timeseries point on the environment's agenda."""
        for ref, series in self._timeseries.items():
            if ref.element_type not in self._relevant_types:
                continue
            for ts, value in series.items():
                self._agenda.append(
                    (self._ts_to_seconds(ts), len(self._agenda), ref, float(value))
                )
        heapq.heapify(self._agenda)
        self._apply_due(environment, clock.time)
        for t_s in sorted({entry[0] for entry in self._agenda}):
            # orphan future: discrete stepping must land on every replay time
            clock.sleep(t_s - clock.time)

    def on_step(
        self, environment: Environment, clock: Clock, step_size_s: float
    ) -> None:
        # on_step runs before the clock advances to the end of the step
        self._apply_due(environment, clock.time + step_size_s)

    def _apply_due(self, environment: Environment, until_s: float) -> None:
        while self._agenda and self._agenda[0][0] <= until_s:
            _, _, ref, value = heapq.heappop(self._agenda)
            self._apply_timeseries_update(ref, value, environment)

    def install(self, agent, **kwargs) -> None:
        """Register standard observers and actions for *agent*.

        A call without ``id`` (as ``world.register`` makes for every agent) binds nothing.

        Parameters
        ----------
        agent:
            The agent to bind.
        **kwargs:
            ``id``: a :class:`ComponentRef` or ``(element_type, index)`` tuple.
        """
        super().install(agent)
        if "id" not in kwargs:
            return
        raw_id = kwargs["id"]
        ref = raw_id if isinstance(raw_id, ComponentRef) else ComponentRef(*raw_id)

        self._ref_to_aid[ref] = agent.aid
        self._observers[agent.aid] = self._build_observers(ref)
        self._actions[agent.aid] = self._build_actions(ref)

    def observe(self, agent_id: str, name: str | None = None) -> Any:
        """All observations of *agent_id* as a dict (``{}`` if unbound), or the one called *name*.

        Observations: ``"statics"`` (row dict of the component's table),
        ``"max_active_power"`` and ``"active_power"`` (MW).
        With *name*, an unbound agent or unknown name raises :class:`KeyError`.
        """
        if name is None:
            return {n: fn() for n, fn in self._observers.get(agent_id, {}).items()}
        observers = self._observers[agent_id]
        return observers[name]()

    def act(self, agent_id: str, action: str, *args: Any, **kwargs: Any) -> None:
        """Invoke *action* for *agent_id*; :class:`KeyError` if it has no such action."""
        self._actions[agent_id][action](*args, **kwargs)

    def entities(self) -> list[Entity]:
        return [
            Entity(f"{ref.element_type}-{ref.index}", ref.element_type, {"id": ref})
            for ref in self.get_possible_components()
        ]

    def has_action(self, agent_id: str, action: str) -> bool:
        return action in self._actions.get(agent_id, {})

    def get_components_by_type(self, types: list[str]) -> list[ComponentRef]:
        """Return :class:`ComponentRef` objects for all components of the given types."""
        refs: list[ComponentRef] = []
        for et in types:
            df = getattr(self._net, et, None)
            if df is None or df.empty:
                continue
            for idx in df.index:
                refs.append(ComponentRef(et, idx))
        return refs

    def get_possible_components(self) -> list[ComponentRef]:
        """Return all components matching ``relevant_types``."""
        return self.get_components_by_type(self._relevant_types)

    def calculate_initial_time(self) -> datetime:
        """Return the earliest timeseries timestamp across all managed components."""
        return self._earliest_timestamp()

    def _build_observers(self, ref: ComponentRef) -> dict[str, Callable[[], Any]]:
        et, idx = ref

        def statics() -> dict:
            return getattr(self._net, et).loc[idx].to_dict()

        def max_active_power() -> float:
            row = getattr(self._net, et).loc[idx]
            return float(row.get(_COL_MAX_P_MW, row.get(_COL_P_MW, float("nan"))))

        def active_power() -> float:
            return float(getattr(self._net, et).at[idx, _COL_P_MW])

        return {
            "statics": statics,
            "max_active_power": max_active_power,
            "active_power": active_power,
        }

    def _build_actions(self, ref: ComponentRef) -> dict[str, Callable]:
        et, idx = ref
        actions: dict[str, Callable] = {}

        if et in (THERMAL, RENEWABLE, STORAGE):

            def regulate(active_power_mw: float) -> None:
                getattr(self._net, et).at[idx, _COL_P_MW] = active_power_mw

            actions["regulate"] = regulate

        return actions

    def _apply_timeseries_update(
        self, ref: ComponentRef, value: float, environment: Environment
    ) -> None:
        et, idx = ref
        if et == RENEWABLE:
            # nominal = max_p_mw before the first update; re-reading it would compound the factors
            nominal = self._nominal.setdefault(
                ref, getattr(self._net, et).at[idx, _COL_MAX_P_MW]
            )
            getattr(self._net, et).at[idx, _COL_MAX_P_MW] = value * nominal
        else:
            getattr(self._net, et).at[idx, _COL_MAX_P_MW] = value

        aid = self._ref_to_aid.get(ref)
        if aid is not None:
            environment.emit_agent_event(PowerUpdateInfo(), aid)

    def _ts_to_seconds(self, ts) -> float:
        if isinstance(ts, datetime):
            return (ts - self._start_dt).total_seconds()
        if hasattr(ts, "to_pydatetime"):
            return (ts.to_pydatetime() - self._start_dt).total_seconds()
        return float(ts)

    def _earliest_timestamp(self) -> datetime:
        earliest: datetime | None = None
        for series in self._timeseries.values():
            if series.empty:
                continue
            first = series.index[0]
            dt = first.to_pydatetime() if hasattr(first, "to_pydatetime") else first
            if earliest is None or dt < earliest:
                earliest = dt
        return earliest or datetime.now(UTC).replace(tzinfo=None)


def calculate_initial_time(behavior: PowerSystemsBehavior) -> datetime:
    """Same as :meth:`PowerSystemsBehavior.calculate_initial_time`."""
    return behavior.calculate_initial_time()


def get_possible_components(behavior: PowerSystemsBehavior) -> list[ComponentRef]:
    """Same as :meth:`PowerSystemsBehavior.get_possible_components`."""
    return behavior.get_possible_components()


def get_components_by_type(
    behavior: PowerSystemsBehavior, types: list[str]
) -> list[ComponentRef]:
    """Same as :meth:`PowerSystemsBehavior.get_components_by_type`."""
    return behavior.get_components_by_type(types)
