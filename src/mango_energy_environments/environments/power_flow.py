"""AC power flow on a pandapower net, interval by interval.

Every interval, the profile values and the agents' setpoints are written into the net and one
pandapower power flow is run: every setpoint moves voltages, line loadings and losses.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandapower as pp
import pandas as pd

from ..contract import EnvInfo, Kind, Quantity
from ..network.model import LOAD, RENEWABLE, STORAGE, THERMAL
from .interval import IntervalBehavior, interval_vocabulary

__all__ = ["PowerFlowBehavior"]

_VOLTAGE_BAND_PU = (0.95, 1.05)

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
        unit, f"{doc} of the last settled interval (``None`` before the first)."
    )


class PowerFlowBehavior(IntervalBehavior):
    """AC power flow on a pandapower net, one interval at a time.

    Each interval, profile values and then the agents' setpoints are written into ``pp_net`` and
    ``pandapower.runpp`` runs. The net is changed in place: after a run, ``pp_net.res_*`` hold
    the last interval.

    The record of a run, besides ``power``, ``net`` and ``cost`` of
    :class:`~mango_energy_environments.environments.interval.IntervalBehavior`: ``vm_pu`` and
    ``loading_percent`` (per interval a Series over buses / lines; ``pd.DataFrame(behavior.vm_pu)``
    gives intervals × buses), ``losses_mw``, ``curtailed_mw`` (one value per interval) and
    ``failed_intervals``.

    Parameters
    ----------
    net:
        A pandapower net with an ``ext_grid``. Agents bind to the in-service rows of ``gen``,
        ``sgen``, ``load`` and ``storage``.
    profiles:
        Absolute ``p_mw`` per table (``"load"``, ``"sgen"``, ``"gen"``, ``"storage"``), time ×
        element index, as :func:`~mango_energy_environments.network.load_simbench` returns
        them. Rows without a profile keep ``p_mw * scaling``.
    steps:
        Number of intervals; default: the length of the profiles (1 without profiles).
    dt_h:
        Interval length in hours; default: the step of the profiles' time index (1 without
        profiles).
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
                "without a setpoint it keeps its ``p_mw`` (or its profile). pandapower holds "
                "its voltage at ``vm_pu`` unless ``min_q_mvar`` = ``max_q_mvar`` fixes its "
                "reactive power.",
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
                "profile or ``p_mw``); ``regulate`` caps it, so the setpoint curtails.",
                {
                    **_POWER,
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
                        "Reactive power from now on (``q_mvar``), > 0 = fed in; not limited "
                        "by the inverter rating.",
                    ),
                },
            ),
            LOAD: Kind(
                "Load (``net.load``): follows its profile at a constant power factor; agents "
                "cannot control it.",
                {**_POWER, **_AT_MY_BUS},
            ),
            STORAGE: Kind(
                "Storage (``net.storage``): follows ``regulate`` within its power limits and "
                "its state of charge, without losses; without a setpoint it keeps its "
                "``p_mw``.",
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
                "Number of (line, interval) pairs above 100 % loading.",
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
                "Number of (bus, interval) pairs outside 0.95 … 1.05 pu.",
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
                "``ext_grid``) at its power, per interval.",
                better="lower",
            ),
            "failed_power_flows": Quantity(
                "1", "Intervals whose power flow did not converge.", better="lower"
            ),
        },
        assumptions=(
            "Quasi-static: one power flow per interval, nothing changes within it.",
            "The ext_grid is the slack: it covers whatever the devices leave open.",
            "Line loading only; transformer loading is in ``pp_net.res_trafo``.",
            "A power flow that does not converge leaves the grid values of its interval NaN "
            "and is counted in ``failed_power_flows``; the run goes on.",
        ),
        public={
            **_PUBLIC,
            "net": Quantity(
                "MW",
                "Power exported to the upstream grid (``ext_grid``) in the last settled "
                "interval, > 0 = surplus (``None`` before the first).",
            ),
            "residual": Quantity(
                "MW",
                "Forecast from the current interval on: load minus available renewable power, "
                "from the profiles, > 0 = deficit (list).",
            ),
            "grid_max_loading_percent": _grid("Highest line loading", "%"),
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
        index = next(iter(profiles.values())).index if profiles else None
        if steps is None:
            steps = 1 if index is None else len(index)
        if dt_h is None:
            dt_h = 1.0 if index is None else _interval_h(index)
        if any(len(df) < steps for df in profiles.values()):
            raise ValueError(f"profiles cover fewer than steps={steps} intervals")
        if any(df.isna().any().any() for df in profiles.values()):
            raise ValueError("profiles contain NaN")

        self.pp_net = net
        load = net.load
        # loads without active power keep their q_mvar as it is
        self._q_per_p = (load.q_mvar / load.p_mw)[load.p_mw != 0]
        self._refs: dict[str, tuple[str, Any]] = {}
        # pandapower's p_mw per interval when no agent intervenes: profile, else p_mw * scaling
        self._defaults: dict[str, pd.DataFrame] = {}
        for table in (THERMAL, RENEWABLE, LOAD, STORAGE):
            rows = net[table][net[table].in_service.astype(bool)]
            frame = pd.DataFrame(
                np.tile(rows.p_mw * rows.scaling, (steps, 1)), columns=rows.index
            )
            if table in profiles:
                given = profiles[table].columns.intersection(frame.columns)
                frame[given] = profiles[table][given].to_numpy()[:steps]
            self._defaults[table] = frame
            self._refs.update({f"{table}-{idx}": (table, idx) for idx in rows.index})
            # from here on p_mw and q_mvar are the effective values
            for column in ("p_mw", "q_mvar"):
                if column in net[table]:
                    net[table][column] *= net[table].scaling
            net[table]["scaling"] = 1.0
        super().__init__(
            {name: table for name, (table, _) in self._refs.items()},
            dt_h,
            steps,
            prices,
        )

        line = net.line[net.line.in_service.astype(bool)]
        self._bus = {name: net[t].at[i, "bus"] for name, (t, i) in self._refs.items()}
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
        self._residual = (
            self._defaults[LOAD].sum(axis=1) - self._defaults[RENEWABLE].sum(axis=1)
        ).tolist()

        self.vm_pu: list[pd.Series] = []
        self.loading_percent: list[pd.Series] = []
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
                if idx in self._q_per_p.index:
                    net.load.at[idx, "q_mvar"] = default * self._q_per_p[idx]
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

        try:
            pp.runpp(net, enforce_q_lims=True)
        except pp.LoadflowNotConverged:
            self.failed_intervals.append(k)
            self.vm_pu.append(pd.Series(np.nan, index=net.bus.index))
            self.loading_percent.append(pd.Series(np.nan, index=net.line.index))
            self.losses_mw.append(math.nan)
            return power, math.nan, math.nan
        self.vm_pu.append(net.res_bus.vm_pu.copy())
        self.loading_percent.append(net.res_line.loading_percent.copy())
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
        if name == "grid_min_vm_pu":
            return float(self.vm_pu[-1].min())
        if name == "grid_max_vm_pu":
            return float(self.vm_pu[-1].max())
        raise KeyError(f"no observation {name!r}")

    def _act(self, device: str, action: str, value: Any) -> None:
        table, idx = self._refs[device]
        self.pp_net[table].at[idx, "q_mvar"] = float(value)

    def kpis(self) -> dict[str, float]:
        vm = pd.DataFrame(self.vm_pu)
        loading = pd.DataFrame(self.loading_percent)
        low, high = _VOLTAGE_BAND_PU
        exported = np.asarray(self.net, dtype=float)
        return {
            "max_loading_percent": float(loading.max().max()),
            "overloaded_line_intervals": float((loading > 100).sum().sum()),
            "min_vm_pu": float(vm.min().min()),
            "max_vm_pu": float(vm.max().max()),
            "voltage_violations": float(((vm < low) | (vm > high)).sum().sum()),
            "losses_mwh": float(np.nansum(self.losses_mw)) * self.dt_h,
            "curtailed_mwh": float(sum(self.curtailed_mw)) * self.dt_h,
            "imported_mwh": float(np.nansum(np.clip(-exported, 0, None))) * self.dt_h,
            "cost_eur": float(np.nansum(self.cost)),
            "failed_power_flows": float(len(self.failed_intervals)),
        }


def _interval_h(index) -> float:
    if not isinstance(index, pd.DatetimeIndex) or len(index) < 2:
        raise ValueError("pass dt_h: the profiles' index gives no interval length")
    return (index[1] - index[0]) / pd.Timedelta(hours=1)


def _number(row: pd.Series, column: str, missing: float) -> float:
    value = row.get(column)
    return missing if value is None or pd.isna(value) else float(value)
