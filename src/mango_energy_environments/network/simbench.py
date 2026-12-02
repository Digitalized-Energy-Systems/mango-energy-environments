"""SimBench source: a SimBench grid as pandapower net + hourly absolute profiles, the input of
:class:`~mango_energy_environments.PowerFlowBehavior` and
:func:`~mango_energy_environments.network.pandapower.from_pandapower`."""

from __future__ import annotations

import warnings

import pandapower as pp
import pandas as pd
import simbench

__all__ = ["load_simbench"]


def load_simbench(
    code: str, freq: str = "h"
) -> tuple[pp.pandapowerNet, dict[str | tuple[str, str], pd.DataFrame]]:
    """Return ``(pp_net, profiles)`` for SimBench grid *code* (e.g. ``"1-EHV-mixed--0-sw"``).

    *profiles*: absolute ``p_mw`` per element table (``"load"``, ``"sgen"``, ``"gen"``,
    ``"storage"``) and the loads' absolute ``q_mvar`` under ``("load", "q_mvar")``, time ×
    element index, averaged from SimBench's 15-min values to *freq*; the real dates are kept.
    Averaging smooths the peaks: on 20 June 2016 in ``1-LV-rural1--0-sw``, the highest line
    loading is 7.63 % with 15-min values (``freq="15min"``) and 6.47 % with hourly ones.
    SimBench nets carry no ``poly_cost``.
    """
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=FutureWarning, module="simbench")
        net = simbench.get_simbench_net(code)
    # simbench leaves pandapower 3's ZIP load shares NaN, so no power flow converges
    const = [c for c in net.load if c.startswith("const_")]
    net.load[const] = net.load[const].fillna(0.0)
    absolute = simbench.get_absolute_values(net, profiles_instead_of_study_cases=True)
    first = pd.to_datetime(
        net.profiles["load"]["time"].iloc[0], format="%d.%m.%Y %H:%M"
    )
    # labels are local time (DST gap and repeat); the rows are consecutive 15-min steps
    time = pd.date_range(first, periods=len(net.profiles["load"]), freq="15min")
    profiles = {}
    for (table, column), df in absolute.items():
        if df.shape[1]:
            key = table if column == "p_mw" else (table, column)
            profiles[key] = df.set_axis(time).resample(freq).mean()
    return net, profiles
