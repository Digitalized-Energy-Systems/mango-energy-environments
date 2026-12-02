"""Power systems scheduling environment.

Uses **pandapower** as the power system data model.
"""

from __future__ import annotations

import heapq
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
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
    "timeseries_from_profiles",
]

_COL_P_MW = "p_mw"
_COL_MAX_P_MW = "max_p_mw"
_COL_MIN_P_MW = "min_p_mw"
_COL_IN_SERVICE = "in_service"
_COL_SCALING = "scaling"
_TABLES = (THERMAL, RENEWABLE, STORAGE, LOAD)
_WAKE_EPS_S = 1e-6


@dataclass(frozen=True)
class PowerUpdateInfo:
    """Emitted to the bound agent when a time-series point is applied to its component.

    The point sets ``max_p_mw``, for a load also ``p_mw``. The event carries no payload; the
    agent re-reads its observer to get the new value.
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


_STATICS = Quantity(
    "-",
    "The component's row of the pandapower table, as a dict, plus its ``poly_cost`` "
    "coefficients (``cp0_eur``, ``cp1_eur_per_mw``, ``cp2_eur_per_mw2``, ...) if it has one.",
)
_P_MAX = Quantity(
    "MW",
    "Current maximum active power ``max_p_mw`` (a renewable's availability, a load's "
    "demand); ``p_mw`` if a gen, load or storage has none.",
)
_P = Quantity("MW", "Active power setpoint ``p_mw``.")
_SET_P = Quantity(
    "MW",
    "Active power setpoint ``p_mw``, within ``[min_p_mw, max_p_mw]`` (a renewable's "
    "``max_p_mw`` is its current availability). Without ``min_p_mw`` the floor is 0 for a "
    "gen or sgen and none for storage; a gen or storage without ``max_p_mw`` has no "
    "ceiling. A value outside, not finite or not a number (``None``, a string) raises "
    "``ValueError``.",
)
_TOTAL = "now, over the in-service rows, as counted in ``imbalance_mwh``."


class PowerSystemsBehavior(EnergyBehavior):
    """Mango environment behavior for power-systems scheduling and dispatch.

    Manages a pandapower network, wires up per-agent observers and actions,
    and replays timeseries data as the simulation progresses.

    ``record`` holds one dict per mango step: ``t_s`` (start), ``dt_s``, ``generation_mw``,
    ``demand_mw``, ``renewable_mw``, ``cost_eur_per_h`` and the power of every gen, sgen and
    storage under its agent id (``gen-0``); ``pd.DataFrame(behavior.record)`` gives a table.
    The 1 µs step that starts at a timeseries point (while agents react to it) is folded into
    the next row. Rows differ in length: weight them by ``dt_s``. The KPIs are computed from it.

    At construction, rows without a timeseries take pandapower's effective power: ``p_mw``
    (and ``q_mvar``) times ``scaling``, after which their ``scaling`` is 1. An sgen without
    ``max_p_mw`` gets its ``p_mw`` as ``max_p_mw``.

    Parameters
    ----------
    net:
        A pandapower net containing buses, generators, loads, and
        (optionally) storage units.
    timeseries:
        Mapping of :class:`ComponentRef` (or ``(element_type, index)`` tuples)
        to :class:`pandas.Series` with a :class:`pandas.DatetimeIndex`.
        Each value is written to ``max_p_mw`` at its timestamp (for loads to ``p_mw`` too);
        for renewables it is per-unit of the initial ``max_p_mw``, or of ``p_mw`` if the
        sgen has none (values above 1 are allowed). Replayed values are absolute: the row's
        ``scaling`` does not apply. A ref to a row that does not exist raises
        :class:`KeyError`, a value that is not finite or negative :class:`ValueError`.
        :func:`timeseries_from_profiles` builds it from ``(pp_net, profiles)``.
    relevant_types:
        Element types that get entities and whose timeseries are replayed. Defaults to all
        four standard types; the KPIs count all four regardless.
    start_datetime:
        Reference point for converting timeseries timestamps to simulation
        seconds.  Defaults to the earliest timestamp found in *timeseries*.
        If *timeseries* has no timestamps, defaults to the current UTC time (naive).
        Mixing time-zone-aware and naive timestamps raises :class:`ValueError`.
    end_s:
        Simulated time (s) at which the environment wakes mango's clock, so that
        ``world.step_until(end_s)`` ends there and the last point counts until *end_s*.
        Without it a discrete run ends at the last event, 1 µs after the last point.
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
            "and announced to the bound agent with ``PowerUpdateInfo``: in the mango step "
            "that starts at that time (the environment makes mango start one there). With "
            "fixed steps, a point is applied at the first step start at or after its time, "
            "and each component is announced once per step, with its latest value. "
            "At ``t`` itself (when ``world.step_until(t)`` ends, or in a task scheduled for "
            "``t``) a point due at ``t`` is not applied yet; the next step applies it. "
            "A discrete run ends at the last event: 1 µs after the last "
            "point unless ``end_s`` wakes the clock later."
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
                    "are per-unit of the initial ``max_p_mw`` (of ``p_mw`` if it has none).",
                ),
                (
                    LOAD,
                    "Load (``net.load``); its timeseries is the demand in MW, written to "
                    "``max_p_mw`` and ``p_mw``.",
                ),
                (STORAGE, "Storage (``net.storage``)."),
            )
        },
        events=(PowerUpdateInfo,),
        kpis={
            "imbalance_mwh": Quantity(
                "MWh",
                "Energy by which generation missed demand, in either direction, over the "
                "simulated time (the integral of their absolute difference). Generation is "
                "gen + sgen - storage charging, each at its ``p_mw`` capped at ``max_p_mw``; "
                "demand is the loads' ``p_mw``. Out-of-service rows count zero.",
                better="lower",
            ),
            "cost_eur": Quantity(
                "EUR",
                "Integral over the simulated time of pandapower's ``poly_cost`` "
                "(cp0 + cp1 P + cp2 P² per hour) of every in-service gen, sgen, storage "
                "and load at the power counted in ``imbalance_mwh``. ``ext_grid`` costs "
                "are not included.",
                better="lower",
            ),
        },
        assumptions=(
            "No power flow: lines and voltages are not evaluated.",
            "No slack: nothing enforces the balance; ``imbalance_mwh`` measures it. "
            "``ext_grid`` is neither an entity nor counted in ``cost_eur``.",
            "``scaling`` applies to rows without a timeseries (folded into ``p_mw`` at "
            "construction); replayed values are absolute.",
            "KPIs cover the simulated time from the start up to the clock.",
        ),
        public={
            "demand_mw": Quantity("MW", "Total demand " + _TOTAL),
            "generation_mw": Quantity("MW", "Total generation " + _TOTAL),
            "renewable_mw": Quantity(
                "MW",
                "Renewable power available now: ``max_p_mw`` of the in-service sgens.",
            ),
        },
    )

    def __init__(
        self,
        net,
        timeseries: dict[ComponentRef | tuple, pd.Series] | None = None,
        relevant_types: list[str] | None = None,
        start_datetime: datetime | None = None,
        end_s: float | None = None,
    ) -> None:
        self._net = net
        self._end_s = end_s
        self._timeseries: dict[ComponentRef, pd.Series] = {
            (k if isinstance(k, ComponentRef) else ComponentRef(*k)): v.sort_index()
            for k, v in (timeseries or {}).items()
        }
        self._relevant_types: list[str] = relevant_types or [
            THERMAL,
            RENEWABLE,
            LOAD,
            STORAGE,
        ]
        for ref, series in self._timeseries.items():
            self._check_ref(ref)
            values = series.to_numpy(dtype=float)
            if not (np.isfinite(values) & (values >= 0)).all():
                raise ValueError(f"timeseries of {ref} must be finite and >= 0")
        naive = {
            series.index.tz is None
            for series in self._timeseries.values()
            if isinstance(series.index, pd.DatetimeIndex)
        }
        if start_datetime is not None:
            naive.add(start_datetime.tzinfo is None)
        if len(naive) > 1:
            raise ValueError(
                "timeseries and start_datetime mix time zone aware and naive timestamps"
            )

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
        for table in _TABLES:
            df = net[table]
            if _COL_SCALING not in df:
                continue
            replayed = [
                r.index
                for r in self._timeseries
                if r.element_type == table and table in self._relevant_types
            ]
            static = ~df.index.isin(replayed)
            for column in (_COL_P_MW, "q_mvar"):
                if column in df:
                    df.loc[static, column] *= df.loc[static, _COL_SCALING]
            df.loc[static, _COL_SCALING] = 1.0
        net[RENEWABLE][_COL_MAX_P_MW] = _sgen_size(net[RENEWABLE])
        # the reference of the per-unit values; re-reading max_p_mw would compound them
        self._nominal: dict[ComponentRef, float] = {
            ref: float(net[RENEWABLE].at[ref.index, _COL_MAX_P_MW])
            for ref in self._timeseries
            if ref.element_type == RENEWABLE
        }
        self._agenda: list[tuple[float, int, ComponentRef, float]] = []
        self.record: list[dict[str, float]] = []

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
            # orphan futures: a wakeup at t ends a step there, the one just after
            # makes mango start a step at t
            clock.sleep(t_s - clock.time)
            clock.sleep(t_s - clock.time + _WAKE_EPS_S)
        if self._end_s is not None:
            clock.sleep(self._end_s - clock.time)

    def on_step(
        self, environment: Environment, clock: Clock, step_size_s: float
    ) -> None:
        # on_step runs before mango advances the clock: everything here happens
        # at clock.time, the start of the step
        self._apply_due(environment, clock.time)
        if step_size_s <= 0:
            return
        row = self._snapshot(clock.time, step_size_s)
        if self.record and self.record[-1]["dt_s"] < 2 * _WAKE_EPS_S:
            settling = self.record.pop()
            row["t_s"], row["dt_s"] = settling["t_s"], settling["dt_s"] + step_size_s
        self.record.append(row)

    def _apply_due(self, environment: Environment, now_s: float) -> None:
        updated: dict[ComponentRef, None] = {}
        while self._agenda and self._agenda[0][0] <= now_s + _WAKE_EPS_S / 2:
            _, _, ref, value = heapq.heappop(self._agenda)
            self._apply_timeseries_update(ref, value)
            updated[ref] = None
        for ref in updated:
            if ref in self._ref_to_aid:
                environment.emit_agent_event(PowerUpdateInfo(), self._ref_to_aid[ref])

    def _power(self) -> dict[str, pd.Series]:
        power = {}
        for table in _TABLES:
            df = self._net[table]
            p = df[_COL_P_MW].where(df[_COL_IN_SERVICE].astype(bool))
            if table != LOAD and _COL_MAX_P_MW in df:
                p = p.clip(upper=df[_COL_MAX_P_MW])
            power[table] = p
        return power

    def _totals(self, power: dict[str, pd.Series]) -> dict[str, float]:
        sgen = self._net[RENEWABLE]
        return {
            "generation_mw": float(
                power[THERMAL].sum() + power[RENEWABLE].sum() - power[STORAGE].sum()
            ),
            "demand_mw": float(power[LOAD].sum()),
            "renewable_mw": float(
                sgen[_COL_MAX_P_MW].where(sgen[_COL_IN_SERVICE].astype(bool)).sum()
            ),
        }

    def _snapshot(self, t_s: float, dt_s: float) -> dict[str, float]:
        power = self._power()
        cost = 0.0
        for r in self._net.poly_cost.itertuples():
            p = power[r.et].get(r.element, math.nan) if r.et in power else math.nan
            if not math.isnan(p):
                cost += r.cp0_eur + r.cp1_eur_per_mw * p + r.cp2_eur_per_mw2 * p**2
        return {
            "t_s": t_s,
            "dt_s": dt_s,
            **self._totals(power),
            "cost_eur_per_h": float(cost),
            **{
                f"{table}-{idx}": float(p)
                for table in (THERMAL, RENEWABLE, STORAGE)
                for idx, p in power[table].items()
            },
        }

    def kpis(self) -> dict[str, float]:
        imbalance = cost = 0.0
        for row in self.record:
            dt_h = row["dt_s"] / 3600
            imbalance += abs(row["generation_mw"] - row["demand_mw"]) * dt_h
            cost += row["cost_eur_per_h"] * dt_h
        return {"imbalance_mwh": imbalance, "cost_eur": cost}

    def install(self, agent, **kwargs) -> None:
        """Register standard observers and actions for *agent*.

        A call without ``id`` (``world.register`` without bind keywords) binds nothing.

        Parameters
        ----------
        agent:
            The agent to bind.
        **kwargs:
            ``id``: a :class:`ComponentRef` or ``(element_type, index)`` tuple. A ref to a
            row that does not exist raises :class:`KeyError`, one that is already bound
            :class:`ValueError`.
        """
        super().install(agent)
        if "id" not in kwargs:
            return
        raw_id = kwargs["id"]
        ref = raw_id if isinstance(raw_id, ComponentRef) else ComponentRef(*raw_id)
        self._check_ref(ref)
        if ref in self._ref_to_aid:
            raise ValueError(f"{ref} is already bound to {self._ref_to_aid[ref]!r}")

        self._ref_to_aid[ref] = agent.aid
        self._observers[agent.aid] = self._build_observers(ref)
        self._actions[agent.aid] = self._build_actions(ref)

    def observe(self, agent_id: str, name: str | None = None) -> Any:
        """All observations of *agent_id* as a dict (``{}`` if unbound), or the one called *name*.

        Observations: ``"statics"`` (row dict of the component's table plus its
        ``poly_cost`` coefficients),
        ``"max_active_power"`` and ``"active_power"`` (MW), and the public
        ``"demand_mw"``, ``"generation_mw"`` and ``"renewable_mw"``, which need no binding.
        With *name*, an unbound agent or unknown name raises :class:`KeyError`.
        """
        if name is None:
            if agent_id not in self._observers:
                return {}
            totals = self._totals(self._power())
            return {n: fn() for n, fn in self._observers[agent_id].items()} | totals
        if name in self.info.public:
            return self._totals(self._power())[name]
        return self._observers[agent_id][name]()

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

    def _check_ref(self, ref: ComponentRef) -> None:
        if (
            ref.element_type not in _TABLES
            or ref.index not in self._net[ref.element_type].index
        ):
            raise KeyError(f"no {ref.element_type} {ref.index!r} in the net")

    def _max_p(self, ref: ComponentRef) -> float:
        row = self._net[ref.element_type].loc[ref.index]
        value = _limit(row, _COL_MAX_P_MW, math.nan)
        return float(row[_COL_P_MW]) if math.isnan(value) else value

    def _build_observers(self, ref: ComponentRef) -> dict[str, Callable[[], Any]]:
        et, idx = ref

        def statics() -> dict:
            row = self._net[et].loc[idx].to_dict()
            cost = self._net.poly_cost
            own = cost[(cost.et == et) & (cost.element == idx)]
            if not own.empty:
                row.update(own.iloc[0].drop(["element", "et"]).to_dict())
            return row

        def active_power() -> float:
            return float(getattr(self._net, et).at[idx, _COL_P_MW])

        return {
            "statics": statics,
            "max_active_power": lambda: self._max_p(ref),
            "active_power": active_power,
        }

    def _build_actions(self, ref: ComponentRef) -> dict[str, Callable]:
        et, idx = ref
        actions: dict[str, Callable] = {}

        if et in (THERMAL, RENEWABLE, STORAGE):

            def regulate(active_power_mw: float) -> None:
                self._check_bounds(et, "regulate", active_power_mw)
                row = self._net[et].loc[idx]
                low = _limit(row, _COL_MIN_P_MW, -math.inf if et == STORAGE else 0.0)
                high = _limit(row, _COL_MAX_P_MW, math.inf)
                if not (
                    math.isfinite(active_power_mw) and low <= active_power_mw <= high
                ):
                    raise ValueError(
                        f"regulate={active_power_mw} outside [{low}, {high}] MW for {ref}"
                    )
                self._net[et].at[idx, _COL_P_MW] = float(active_power_mw)

            actions["regulate"] = regulate

        return actions

    def _apply_timeseries_update(self, ref: ComponentRef, value: float) -> None:
        et, idx = ref
        table = self._net[et]
        if et == RENEWABLE:
            value *= self._nominal[ref]
        table.at[idx, _COL_MAX_P_MW] = value
        if et == LOAD:
            table.at[idx, _COL_P_MW] = value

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


def _limit(row: pd.Series, column: str, missing: float) -> float:
    value = row.get(column)
    return missing if value is None or pd.isna(value) else float(value)


def _sgen_size(sgen: pd.DataFrame) -> pd.Series:
    return (
        sgen.get(_COL_MAX_P_MW, sgen[_COL_P_MW]).astype(float).fillna(sgen[_COL_P_MW])
    )


def timeseries_from_profiles(pp_net, profiles) -> dict[ComponentRef, pd.Series]:
    """The *timeseries* of :class:`PowerSystemsBehavior` from ``(pp_net, profiles)`` as
    :func:`~mango_energy_environments.network.load_simbench` and
    :func:`~mango_energy_environments.network.load_oberrhein` return them.

    Every load gets its ``p_mw`` profile (MW), every sgen its profile per unit of its
    ``max_p_mw``, or of its ``p_mw`` if it has none, with negative values (a unit's own
    consumption, as in SimBench) set to 0. Other profiles (``gen``, ``storage``, load
    ``q_mvar``) are not used.
    """
    loads = profiles.get(LOAD, pd.DataFrame())
    sgens = profiles.get(RENEWABLE, pd.DataFrame())
    size = _sgen_size(pp_net[RENEWABLE])
    return {ComponentRef(LOAD, i): s for i, s in loads.items()} | {
        ComponentRef(RENEWABLE, i): (s / size[i]).clip(lower=0.0)
        for i, s in sgens.items()
    }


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
