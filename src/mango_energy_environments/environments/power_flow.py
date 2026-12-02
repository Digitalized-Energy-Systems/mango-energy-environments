"""AC power flow on a pandapower net, interval by interval.

Every interval, the profile values and the agents' setpoints are written into the net and one
pandapower power flow is run: every setpoint moves voltages, line loadings and losses.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandapower as pp
import pandapower.topology as topology
import pandas as pd
from pandapower.auxiliary import ControllerNotConverged, NetCalculationNotConverged
from pandapower.control import run_control

from ..contract import EnvInfo, Kind, Quantity
from ..network.model import LOAD, RENEWABLE, STORAGE, THERMAL
from .interval import IntervalBehavior, interval_vocabulary

__all__ = ["PowerFlowBehavior"]

_VOLTAGE_BAND_PU = (0.95, 1.05)
_LOAD_Q = (LOAD, "q_mvar")
_FAILED = (pp.LoadflowNotConverged, ControllerNotConverged, NetCalculationNotConverged)
_WITHOUT_GRID = {"curtailed_mwh", "failed_power_flows"}

_OBSERVATIONS, _ACTIONS, _PUBLIC = interval_vocabulary("MW", "EUR/MWh")
_POWER = {"power": _OBSERVATIONS["power"]}
_AT_MY_BUS = {
    "vm_pu": Quantity(
        "pu",
        "Voltage at my bus in the last settled interval (``None`` before the first, "
        "NaN if its power flow failed).",
    ),
    "loading_percent": Quantity(
        "%",
        "Highest loading of the lines at my bus in the last settled interval "
        "(``None`` before the first, NaN if its power flow failed or no line ends there).",
    ),
}


def _grid(doc: str, unit: str) -> Quantity:
    return Quantity(
        unit,
        f"{doc} of the last settled interval (``None`` before the first, NaN if its "
        "power flow failed).",
    )


class PowerFlowBehavior(IntervalBehavior):
    """AC power flow on a pandapower net, one interval at a time.

    The environment works on a copy of *net*, ``pp_net``. Each interval, profile values and then
    the agents' setpoints are written into ``pp_net`` and pandapower's ``run_control`` runs: a
    power flow in which the controllers stored in the net (``net.controller``) act. After a run,
    ``pp_net.res_*`` hold the last interval; the ``res_*`` tables of *net* are left untouched,
    with whatever results they held before.

    ``time_index`` labels the intervals: the profiles' index cut to *steps*, else
    ``RangeIndex(steps)``. The record of a run, besides ``power``, ``net`` and ``cost`` of
    :class:`~mango_energy_environments.environments.interval.IntervalBehavior`: ``vm_pu``,
    ``loading_percent`` and ``trafo_loading_percent`` (per interval a Series over buses / lines /
    transformers, named by its ``time_index`` label; ``pd.DataFrame(behavior.vm_pu)`` gives
    intervals × buses), ``losses_mw``, ``curtailed_mw`` (one value per interval) and
    ``failed_intervals``.

    Parameters
    ----------
    net:
        A pandapower net with an in-service ``ext_grid``. Agents bind to the in-service rows of
        ``gen``, ``sgen``, ``load`` and ``storage``; each must be connected to an ``ext_grid``
        through in-service buses, else a ``ValueError`` is raised.
    profiles:
        Absolute ``p_mw`` per table (``"load"``, ``"sgen"``, ``"gen"``, ``"storage"``) and
        absolute load ``q_mvar`` under ``("load", "q_mvar")``, time × element index, as
        :func:`~mango_energy_environments.network.load_simbench` returns them. A profile
        replaces ``p_mw * scaling`` (it is not multiplied by ``scaling``); rows without a
        ``p_mw`` profile keep ``p_mw * scaling``; loads without a ``q_mvar`` profile keep their
        power factor ``q_mvar / p_mw``.
    steps:
        Number of intervals from the first row of the profiles; default: the length of the
        profiles (1 without profiles). To start later, slice the profiles, e.g.
        ``{key: df.loc["2016-06-20"] for key, df in profiles.items()}``.
    dt_h:
        Interval length in hours; default: the step of the profiles' time index (1 without
        profiles). Required if the profiles' index holds no times.
    prices:
        One price per interval (EUR/MWh) for the ``prices`` observation, or ``None``.
    """

    info = EnvInfo(
        title="Power flow (pandapower)",
        summary=(
            "An AC power flow on a pandapower net, interval by interval: agents set active "
            "(and reactive) power, and every setpoint moves voltages, line loadings and losses."
        ),
        backend="pandapower (AC power flow, Newton-Raphson)",
        requires="Nothing beyond the package dependencies.",
        time=(
            "Intervals of ``dt_h`` hours, from the profiles' time index. When mango's clock "
            "reaches the end of interval k, the environment writes the profile values and the "
            "setpoints in force into the net and runs one power flow."
        ),
        conventions=(
            "``power``, ``regulate``, ``schedule``, ``net``: > 0 = feed-in (generation, "
            "discharging); ``set_q`` > 0 = reactive power fed in. pandapower's own tables keep "
            "pandapower's signs (load and storage positive = consumption). Agent ids from "
            "``entities()``: ``<table>-<index>``, e.g. ``gen-0``."
        ),
        kinds={
            THERMAL: Kind(
                "Generator (``net.gen``): follows ``regulate`` within ``[p_min, p_max]``; "
                "without a setpoint it keeps ``p_mw * scaling`` (or its profile), within the "
                "same bounds. pandapower "
                "holds its voltage at ``vm_pu`` unless ``min_q_mvar`` = ``max_q_mvar`` fixes "
                "its reactive power.",
                {
                    **_POWER,
                    "params": Quantity(
                        "-",
                        "``p_min``, ``p_max`` (MW, from ``min_p_mw`` / ``max_p_mw``, ±inf if "
                        "missing); ``a`` (EUR/MW²h), ``b`` (EUR/MWh) from ``poly_cost``: "
                        "cost a P² + b P per hour.",
                    ),
                    **_AT_MY_BUS,
                },
                _ACTIONS,
            ),
            RENEWABLE: Kind(
                "Static generator (``net.sgen``), e.g. PV: feeds all that is available (its "
                "profile, else ``p_mw * scaling``); ``regulate`` caps it, so the setpoint "
                "curtails.",
                {
                    **_POWER,
                    "params": Quantity(
                        "-",
                        "``sn_mva``: inverter rating in MVA, the limit of ``set_q`` (inf if "
                        "missing).",
                    ),
                    "available_mw": Quantity(
                        "MW",
                        "Available power from the current interval on (list), from the "
                        "profile; also the forecast.",
                    ),
                    **_AT_MY_BUS,
                },
                {
                    **_ACTIONS,
                    "set_q": Quantity(
                        "Mvar",
                        "Reactive power from now on (``q_mvar``), > 0 = fed in; limited to "
                        "± the inverter rating ``sn_mva`` (if given), whatever the active power.",
                    ),
                },
            ),
            LOAD: Kind(
                "Load (``net.load``): follows its profiles, the reactive power at a constant "
                "power factor unless it has a ``q_mvar`` profile; agents cannot control it.",
                {**_POWER, **_AT_MY_BUS},
            ),
            STORAGE: Kind(
                "Storage (``net.storage``): follows ``regulate`` within its power limits and "
                "its state of charge, without losses; without a setpoint it keeps "
                "``p_mw * scaling`` (or its profile).",
                {
                    **_POWER,
                    "params": Quantity(
                        "-",
                        "``capacity`` (MWh, ``max_e_mwh``), ``p_min`` (charging, < 0) and "
                        "``p_max`` (discharging) in MW, from ``max_p_mw`` / ``min_p_mw``.",
                    ),
                    "state": Quantity(
                        "-",
                        "``soc``: stored energy in MWh after the last settled interval.",
                    ),
                    **_AT_MY_BUS,
                },
                _ACTIONS,
            ),
        },
        kpis={
            "max_loading_percent": Quantity(
                "%", "Highest line loading over all intervals.", better="lower"
            ),
            "overloaded_line_intervals": Quantity(
                "1",
                "Number of (line, interval) pairs above the line's ``max_loading_percent`` "
                "(100 % where missing).",
                better="lower",
            ),
            "max_trafo_loading_percent": Quantity(
                "%",
                "Highest transformer loading over all intervals (NaN without transformers).",
                better="lower",
            ),
            "overloaded_trafo_intervals": Quantity(
                "1",
                "Number of (transformer, interval) pairs above the transformer's "
                "``max_loading_percent`` (100 % where missing).",
                better="lower",
            ),
            "min_vm_pu": Quantity(
                "pu", "Lowest bus voltage over all intervals.", better="higher"
            ),
            "max_vm_pu": Quantity(
                "pu", "Highest bus voltage over all intervals.", better="lower"
            ),
            "voltage_violations": Quantity(
                "1",
                "Number of (bus, interval) pairs outside the bus's ``min_vm_pu`` … "
                "``max_vm_pu`` (0.95 … 1.05 pu where missing).",
                better="lower",
            ),
            "losses_mwh": Quantity("MWh", "Grid losses.", better="lower"),
            "curtailed_mwh": Quantity(
                "MWh", "Available renewable energy not fed in.", better="lower"
            ),
            "imported_mwh": Quantity(
                "MWh", "Energy drawn from the upstream grid.", better="lower"
            ),
            "cost_eur": Quantity(
                "EUR",
                "Sum of ``cost``: pandapower's ``poly_cost`` of every element (including "
                "``ext_grid``) at its power, per interval. A linear ``ext_grid`` cost applies "
                "both ways: export earns the import price. 0 for a net without ``poly_cost``.",
                better="lower",
            ),
            "failed_power_flows": Quantity(
                "1",
                "Intervals whose power flow (or controller loop) did not converge.",
                better="lower",
            ),
        },
        assumptions=(
            "Quasi-static: one power flow per interval, nothing changes within it.",
            "The ext_grid is the slack: it covers whatever the devices leave open.",
            "Controllers stored in the net (``net.controller``) act in every power flow.",
            "Loading of lines and two-winding transformers; three-winding transformers only "
            "in ``pp_net.res_trafo3w``.",
            "A power flow (or controller loop) that does not converge leaves the grid values "
            "of its interval NaN and is counted in ``failed_power_flows``; every other KPI "
            "but ``curtailed_mwh`` is then NaN (``kpis(skip_failed=True)``: over the converged "
            "intervals only). The run goes on.",
        ),
        public={
            **_PUBLIC,
            "net": Quantity(
                "MW",
                "Power exported to the upstream grid (``ext_grid``) in the last settled "
                "interval, > 0 = surplus (``None`` before the first, NaN if its power flow "
                "failed).",
            ),
            "residual": Quantity(
                "MW",
                "Forecast from the current interval on: load minus available renewable power, "
                "from the profiles, > 0 = deficit (list).",
            ),
            "grid_max_loading_percent": _grid("Highest line loading", "%"),
            "grid_max_trafo_loading_percent": _grid(
                "Highest transformer loading (NaN without transformers)", "%"
            ),
            "grid_min_vm_pu": _grid("Lowest bus voltage", "pu"),
            "grid_max_vm_pu": _grid("Highest bus voltage", "pu"),
        },
    )

    def __init__(
        self,
        net,
        profiles: dict[str, pd.DataFrame] | None = None,
        *,
        steps: int | None = None,
        dt_h: float | None = None,
        prices: Sequence[float] | None = None,
    ) -> None:
        profiles = profiles or {}
        unknown = set(profiles) - {THERMAL, RENEWABLE, LOAD, STORAGE, _LOAD_Q}
        if unknown:
            raise ValueError(f"profiles for unknown tables: {unknown}")
        index = next(iter(profiles.values())).index if profiles else None
        if steps is None:
            steps = 1 if index is None else len(index)
        if dt_h is None:
            dt_h = 1.0 if index is None else _interval_h(index)
        if any(len(df) < steps for df in profiles.values()):
            raise ValueError(f"profiles cover fewer than steps={steps} intervals")
        if any(df.isna().any().any() for df in profiles.values()):
            raise ValueError("profiles contain NaN")

        if not net.ext_grid.in_service.any():
            raise ValueError("the net has no in-service ext_grid (slack)")
        net = self.pp_net = copy.deepcopy(net)
        self.time_index = pd.RangeIndex(steps) if index is None else index[:steps]
        load = net.load[net.load.in_service.astype(bool)]
        # taken before scaling is folded into p_mw: a scaling of 0 would hide it
        q_per_p = load.q_mvar / load.p_mw.where(load.p_mw != 0)
        self._refs: dict[str, tuple[str, Any]] = {}
        # pandapower's p_mw per interval when no agent intervenes: profile, else p_mw * scaling
        self._defaults: dict[str, pd.DataFrame] = {}
        for table in (THERMAL, RENEWABLE, LOAD, STORAGE):
            rows = net[table][net[table].in_service.astype(bool)]
            frame = pd.DataFrame(
                np.tile(rows.p_mw * rows.scaling, (steps, 1)), columns=rows.index
            )
            self._defaults[table] = _overlay(frame, profiles.get(table), steps)
            self._refs.update({f"{table}-{idx}": (table, idx) for idx in rows.index})
            # from here on p_mw and q_mvar are the effective values
            for column in ("p_mw", "q_mvar"):
                if column in net[table]:
                    net[table][column] *= net[table].scaling
            net[table]["scaling"] = 1.0
        # loads without active power keep their q_mvar as it is
        self._load_q = _overlay(
            (self._defaults[LOAD] * q_per_p).fillna(net.load.q_mvar),
            profiles.get(_LOAD_Q),
            steps,
        )
        super().__init__(
            {name: table for name, (table, _) in self._refs.items()},
            dt_h,
            steps,
            prices,
        )

        line = net.line[net.line.in_service.astype(bool)]
        self._bus = {name: net[t].at[i, "bus"] for name, (t, i) in self._refs.items()}
        cut = topology.unsupplied_buses(net) | set(
            net.bus.index[~net.bus.in_service.astype(bool)]
        )
        if unconnected := [name for name, bus in self._bus.items() if bus in cut]:
            raise ValueError(f"no connection to an ext_grid: {unconnected}")
        self._vm_min = _limit(net.bus, "min_vm_pu", _VOLTAGE_BAND_PU[0])
        self._vm_max = _limit(net.bus, "max_vm_pu", _VOLTAGE_BAND_PU[1])
        self._line_max = _limit(net.line, "max_loading_percent", 100.0)
        self._trafo_max = _limit(net.trafo, "max_loading_percent", 100.0)
        self._lines = {
            name: line.index[(line.from_bus == bus) | (line.to_bus == bus)]
            for name, bus in self._bus.items()
        }
        cost = {
            (r.et, r.element): (float(r.cp2_eur_per_mw2), float(r.cp1_eur_per_mw))
            for r in net.poly_cost.itertuples()
        }
        self._params: dict[str, dict] = {}
        self._soc: dict[str, float] = {}
        for name, (table, idx) in self._refs.items():
            row = net[table].loc[idx]
            if table == THERMAL:
                a, b = cost.get((table, idx), (0.0, 0.0))
                self._params[name] = {
                    "p_min": _number(row, "min_p_mw", -math.inf),
                    "p_max": _number(row, "max_p_mw", math.inf),
                    "a": a,
                    "b": b,
                }
            elif table == STORAGE:
                capacity = float(row.max_e_mwh)
                self._params[name] = {
                    "capacity": capacity,
                    "p_min": -_number(row, "max_p_mw", math.inf),
                    "p_max": -_number(row, "min_p_mw", -math.inf),
                }
                self._soc[name] = capacity * _number(row, "soc_percent", 0.0) / 100
            elif table == RENEWABLE:
                self._params[name] = {"sn_mva": _number(row, "sn_mva", math.inf)}
        self._residual = (
            self._defaults[LOAD].sum(axis=1) - self._defaults[RENEWABLE].sum(axis=1)
        ).tolist()

        self.vm_pu: list[pd.Series] = []
        self.loading_percent: list[pd.Series] = []
        self.trafo_loading_percent: list[pd.Series] = []
        self.losses_mw: list[float] = []
        self.curtailed_mw: list[float] = []
        self.failed_intervals: list[int] = []

    def _settle(self, environment, k: int) -> tuple[dict[str, float], float, float]:
        net = self.pp_net
        power: dict[str, float] = {}
        curtailed = 0.0
        for name, (table, idx) in self._refs.items():
            default = self._defaults[table].at[k, idx]
            setpoint = self.setpoints[name]
            if table == LOAD:
                p = -default
                net.load.at[idx, "q_mvar"] = self._load_q.at[k, idx]
            elif table == RENEWABLE:
                p = default if setpoint is None else min(max(setpoint, 0.0), default)
                curtailed += default - p
            else:
                params = self._params[name]
                if setpoint is None:
                    setpoint = default if table == THERMAL else -default
                p = min(max(setpoint, params["p_min"]), params["p_max"])
                if table == STORAGE:
                    soc = self._soc[name]
                    p = min(
                        max(p, (soc - params["capacity"]) / self.dt_h), soc / self.dt_h
                    )
                    self._soc[name] = float(soc - p * self.dt_h)
            power[name] = float(p)
            net[table].at[idx, "p_mw"] = p if table in (THERMAL, RENEWABLE) else -p
        self.curtailed_mw.append(float(curtailed))

        t = self.time_index[k]
        try:
            run_control(net, enforce_q_lims=True)
        except _FAILED:
            self.failed_intervals.append(k)
            for record, table in (
                (self.vm_pu, net.bus),
                (self.loading_percent, net.line),
                (self.trafo_loading_percent, net.trafo),
            ):
                record.append(pd.Series(np.nan, index=table.index, name=t))
            self.losses_mw.append(math.nan)
            return power, math.nan, math.nan
        self.vm_pu.append(net.res_bus.vm_pu.rename(t))
        self.loading_percent.append(net.res_line.loading_percent.rename(t))
        self.trafo_loading_percent.append(net.res_trafo.loading_percent.rename(t))
        self.losses_mw.append(float(-net.res_bus.p_mw.sum()))
        cost = 0.0
        for r in net.poly_cost.itertuples():
            p = net[f"res_{r.et}"].at[r.element, "p_mw"]
            cost += r.cp0_eur + r.cp1_eur_per_mw * p + r.cp2_eur_per_mw2 * p**2
        return power, float(-net.res_ext_grid.p_mw.sum()), float(cost) * self.dt_h

    def _observe(self, device: str | None, name: str) -> Any:
        if name == "residual":
            return self._residual[self.k :]
        if name == "params":
            return dict(self._params[device])
        if name == "state":
            return {"soc": self._soc[device]}
        if name == "available_mw":
            return (
                self._defaults[RENEWABLE][self._refs[device][1]].iloc[self.k :].tolist()
            )
        if not self.vm_pu:
            return None
        if name == "vm_pu":
            return float(self.vm_pu[-1][self._bus[device]])
        if name == "loading_percent":
            return float(self.loading_percent[-1].loc[self._lines[device]].max())
        if name == "grid_max_loading_percent":
            return float(self.loading_percent[-1].max())
        if name == "grid_max_trafo_loading_percent":
            return float(self.trafo_loading_percent[-1].max())
        if name == "grid_min_vm_pu":
            return float(self.vm_pu[-1].min())
        if name == "grid_max_vm_pu":
            return float(self.vm_pu[-1].max())
        raise KeyError(f"no observation {name!r}")

    def _act(self, device: str, action: str, value: Any) -> None:
        table, idx = self._refs[device]
        self._check_bounds(self.devices[device], action, value)
        rating = self._params[device]["sn_mva"]
        self.pp_net[table].at[idx, "q_mvar"] = min(max(float(value), -rating), rating)

    def kpis(self, skip_failed: bool = False) -> dict[str, float]:
        """The KPIs of ``info.kpis``. By default a failed power flow makes every KPI but
        ``curtailed_mwh`` and ``failed_power_flows`` NaN; with *skip_failed*, every KPI but
        ``failed_power_flows`` covers the converged intervals only, and ``converged_share``
        (converged / settled intervals) is added."""
        failed = set(self.failed_intervals) if skip_failed else set()

        def kept(record: list) -> list:
            return [v for k, v in enumerate(record) if k not in failed]

        vm = pd.DataFrame(kept(self.vm_pu))
        line = pd.DataFrame(kept(self.loading_percent))
        trafo = pd.DataFrame(kept(self.trafo_loading_percent))
        exported = np.asarray(kept(self.net), dtype=float)
        kpis = {
            "max_loading_percent": float(line.max().max()),
            "overloaded_line_intervals": float(line.gt(self._line_max).sum().sum()),
            "max_trafo_loading_percent": float(trafo.max().max()),
            "overloaded_trafo_intervals": float(trafo.gt(self._trafo_max).sum().sum()),
            "min_vm_pu": float(vm.min().min()),
            "max_vm_pu": float(vm.max().max()),
            "voltage_violations": float(
                (vm.lt(self._vm_min) | vm.gt(self._vm_max)).sum().sum()
            ),
            "losses_mwh": float(np.sum(kept(self.losses_mw))) * self.dt_h,
            "curtailed_mwh": float(sum(kept(self.curtailed_mw))) * self.dt_h,
            "imported_mwh": float(np.clip(-exported, 0, None).sum()) * self.dt_h,
            "cost_eur": float(np.sum(kept(self.cost))),
            "failed_power_flows": float(len(self.failed_intervals)),
        }
        if skip_failed:
            settled = len(self.vm_pu)
            kpis["converged_share"] = (
                (settled - len(failed)) / settled if settled else math.nan
            )
        elif self.failed_intervals:
            # a failed interval would drop out of every sum, extreme and count unnoticed
            kpis = {k: v if k in _WITHOUT_GRID else math.nan for k, v in kpis.items()}
        return kpis


def _interval_h(index) -> float:
    if not isinstance(index, pd.DatetimeIndex) or len(index) < 2:
        raise ValueError("pass dt_h: the profiles' index gives no interval length")
    return (index[1] - index[0]) / pd.Timedelta(hours=1)


def _number(row: pd.Series, column: str, missing: float) -> float:
    value = row.get(column)
    return missing if value is None or pd.isna(value) else float(value)


def _limit(table: pd.DataFrame, column: str, missing: float) -> pd.Series:
    if column not in table:
        return pd.Series(missing, index=table.index)
    return table[column].astype(float).fillna(missing)


def _overlay(
    frame: pd.DataFrame, profile: pd.DataFrame | None, steps: int
) -> pd.DataFrame:
    if profile is not None:
        given = profile.columns.intersection(frame.columns)
        frame[given] = profile[given].to_numpy()[:steps]
    return frame
