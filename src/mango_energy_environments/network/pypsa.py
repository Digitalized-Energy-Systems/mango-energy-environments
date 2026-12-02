"""PyPSA source: convert a ``pypsa.Network`` into a :class:`Network`.

Also a PyPSA-only step for building dataset files (it writes back a PyPSA network):
``keep_buses``.
"""

from __future__ import annotations

import logging
import re

from .model import LOAD, RENEWABLE, STORAGE, THERMAL, Component, Network, bridge_lines

logger = logging.getLogger(__name__)

__all__ = ["from_pypsa", "keep_buses"]

# PyPSA component types the converter maps (or that only hold catalogue data).
_PYPSA_MAPPED = {
    *(
        "Bus",
        "Carrier",
        "Generator",
        "Load",
        "StorageUnit",
        "Line",
        "Link",
        "Transformer",
    ),
    *("LineType", "TransformerType", "SubNetwork", "Shape"),
}


def from_pypsa(n) -> Network:
    """Convert a ``pypsa.Network`` into a :class:`Network` (full horizon; cut by the caller).

    Renewable = generator with a time-varying ``p_max_pu``, else thermal. Lines, transformers
    and links count as connections. A StorageUnit keeps ``carrier``, ``p_nom``, ``max_hours``,
    its efficiencies and ``state_of_charge_initial``; inflow, standing loss and cyclic state of
    charge are ignored. Buses without components are dropped (a warning names them; a path
    through dropped buses becomes a direct line between the buses at its ends).

    Ignored, with a warning: other component types such as ``Store``, snapshot weightings (every snapshot is one step of the time index)
    and time-varying ``marginal_cost`` (the static value is used). Multi-period snapshots are
    not supported.
    """
    for c in n.components:
        if len(c.static) and c.name not in _PYPSA_MAPPED:
            logger.warning("from_pypsa: %d %s ignored", len(c.static), c.name)
    if (n.snapshot_weightings != 1).any().any():
        logger.warning("from_pypsa: snapshot weightings ignored")
    if not (
        n.generators_t.marginal_cost.empty and n.storage_units_t.marginal_cost.empty
    ):
        logger.warning(
            "from_pypsa: time-varying marginal_cost ignored (static value used)"
        )

    components: dict[str, Component] = {}

    def add(name: str, component: Component) -> None:
        if name in components:
            raise ValueError(f"component name {name!r} used twice")
        components[name] = component

    profiled = set(n.generators_t.p_max_pu.columns)
    g_max = n.get_switchable_as_dense("Generator", "p_max_pu")
    g_min = n.get_switchable_as_dense("Generator", "p_min_pu")
    for name, g in n.generators.iterrows():
        add(
            name,
            Component(
                RENEWABLE if name in profiled else THERMAL,
                g.bus,
                (g_min[name] * g.p_nom).to_numpy(),
                (g_max[name] * g.p_nom).to_numpy(),
                cost=(float(g.marginal_cost), float(g.marginal_cost_quadratic)),
                params={"carrier": g.carrier, "p_nom": float(g.p_nom)},
            ),
        )

    p_set = n.get_switchable_as_dense("Load", "p_set")
    for name, load in n.loads.iterrows():
        demand = p_set[name].to_numpy()
        add(name, Component(LOAD, load.bus, demand, demand))

    s_max = n.get_switchable_as_dense("StorageUnit", "p_max_pu")
    s_min = n.get_switchable_as_dense("StorageUnit", "p_min_pu")
    for name, su in n.storage_units.iterrows():
        add(
            name,
            Component(
                STORAGE,
                su.bus,
                (s_min[name] * su.p_nom).to_numpy(),
                (s_max[name] * su.p_nom).to_numpy(),
                cost=(float(su.marginal_cost), 0.0),
                params={
                    "carrier": su.carrier,
                    "max_hours": float(su.max_hours),
                    "efficiency_store": float(su.efficiency_store),
                    "efficiency_dispatch": float(su.efficiency_dispatch),
                    "state_of_charge_initial": float(su.state_of_charge_initial),
                    "p_nom": float(su.p_nom),
                },
            ),
        )

    used = {c.bus for c in components.values()}
    empty = sorted(set(n.buses.index) - used)
    if empty:
        logger.warning(
            "from_pypsa: %d buses without components dropped: %s", len(empty), empty
        )
    lines = bridge_lines(
        [
            *zip(n.lines.bus0, n.lines.bus1),
            *zip(n.transformers.bus0, n.transformers.bus1),
            *zip(n.links.bus0, n.links.bus1),
        ],
        used,
    )
    return Network(n.snapshots, components, lines)


def keep_buses(n, buses) -> None:
    """Keep only *buses*: drop every other bus, the elements attached to it and every branch
    with an end outside."""
    drop = n.buses.index.difference(buses)
    for c in n.components:
        if c.name == "Bus" or c.static.empty:
            continue
        cols = [col for col in c.static.columns if re.fullmatch(r"bus\d*", col)]
        if cols:
            n.remove(c.name, c.static.index[c.static[cols].isin(drop).any(axis=1)])
    n.remove("Bus", drop)
