"""Oberrhein source: pandapower's MV Oberrhein grid over one day with five dispatchable
generators, as ``(pp_net, profiles)`` in the format of
:func:`~mango_energy_environments.network.load_simbench`."""

from __future__ import annotations

import numpy as np
import pandapower as pp
import pandapower.networks as pn
import pandas as pd

__all__ = ["load_oberrhein"]

# share of the peak load per hour, evening peak at 18:00
_LOAD_SHAPE = [
    *(0.55, 0.50, 0.48, 0.47, 0.48, 0.52, 0.62, 0.74, 0.82, 0.85, 0.86, 0.87),
    *(0.88, 0.85, 0.83, 0.82, 0.85, 0.93, 1.00, 0.98, 0.92, 0.82, 0.70, 0.60),
]
_PV_SHAPE = np.clip(np.sin(np.pi * (np.arange(24) - 6) / 12), 0.0, None)
# bus: (a, b) of the cost a P² + b P per hour; 0 … 20 MW each
_GENERATORS = {
    78: (0.12, 14.0),
    35: (0.10, 15.5),
    240: (0.11, 15.0),
    241: (0.09, 16.0),
    72: (0.13, 14.5),
}
_IMPORT_EUR_PER_MWH = 25.0


def load_oberrhein(
    load_scale: float = 1.6, pv_scale: float = 0.0
) -> tuple[pp.pandapowerNet, dict[str, pd.DataFrame]]:
    """Return ``(pp_net, profiles)``: the MV Oberrhein grid (20 kV) over one day, hourly.

    The loads follow a daily profile whose 18:00 peak is *load_scale* × the loads of
    ``pandapower.networks.mv_oberrhein()``; the 153 PV units follow a clear-sky profile whose
    noon peak is *pv_scale* × their rated power. With the defaults, the 18:00 peak loads lines
    up to 97 % and pulls voltages down to 0.92 pu.

    The profiles are absolute ``p_mw``, not shares to be multiplied by ``scaling``: the loads'
    peak is *load_scale* × ``p_mw * scaling`` (``mv_oberrhein()``'s load scenario scales its
    loads by 0.6), the PV peak *pv_scale* × ``p_mw`` (= ``sn_mva``; that scenario's PV
    ``scaling`` of 0 is not applied). The net keeps those ``scaling`` values, so running
    pandapower on it with these profiles needs ``scaling`` = 1 first.

    Five generators (``net.gen`` 0–4: 0 … 20 MW, ``poly_cost`` a P² + b P) stand idle at 0 MW
    until an agent dispatches them; they run at power factor 1. Power from the upstream grid
    costs 25 EUR/MWh (``poly_cost`` of the ``ext_grid``); in the power-flow environment, power
    fed back earns the same.
    """
    net = pn.mv_oberrhein()
    time = pd.date_range("2024-06-03", periods=24, freq="h")
    load = (net.load.p_mw * net.load.scaling * load_scale).to_numpy()
    profiles = {
        "load": pd.DataFrame(np.outer(_LOAD_SHAPE, load), time, net.load.index),
        "sgen": pd.DataFrame(
            np.outer(_PV_SHAPE, net.sgen.p_mw * pv_scale), time, net.sgen.index
        ),
    }
    for i, (bus, (a, b)) in enumerate(_GENERATORS.items()):
        gen = pp.create_gen(
            net,
            bus,
            0.0,
            min_p_mw=0.0,
            max_p_mw=20.0,
            min_q_mvar=0.0,
            max_q_mvar=0.0,
            name=f"gen_{i + 1}",
        )
        pp.create_poly_cost(net, gen, "gen", cp1_eur_per_mw=b, cp2_eur_per_mw2=a)
    for i in net.ext_grid.index:
        pp.create_poly_cost(net, i, "ext_grid", cp1_eur_per_mw=_IMPORT_EUR_PER_MWH)
    return net, profiles
