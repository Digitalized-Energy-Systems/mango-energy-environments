"""The backend-neutral network the copper plate runs, whatever source it was converted from.

Sources (PyPSA, pandapower) are converted into a :class:`Network` (``from_<source>``), then
prepared with the source-independent steps in ``prepare``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from itertools import combinations, product
from typing import Any

import networkx as nx
import numpy as np
import pandas as pd

__all__ = [
    "THERMAL",
    "RENEWABLE",
    "LOAD",
    "STORAGE",
    "Component",
    "Network",
    "connection_graph",
]

# Component kinds; the values double as pandapower table names (PowerSystemsBehavior uses them).
#: Synchronous / thermal generator.
THERMAL = "gen"
#: Static / renewable generator (wind, solar, run-of-river).
RENEWABLE = "sgen"
#: Demand / load.
LOAD = "load"
#: Energy storage / battery.
STORAGE = "storage"


@dataclass
class Component:
    """One component. Power in MW per time step; positive = injection (load: consumption)."""

    #: :data:`THERMAL`, :data:`RENEWABLE`, :data:`LOAD` or :data:`STORAGE`.
    kind: str
    #: Bus id.
    bus: str
    #: Lower power bound per time step (MW).
    p_min: np.ndarray
    #: Upper power bound per time step (MW); for a load its demand.
    p_max: np.ndarray
    #: Linear cost c1 in €/MWh and quadratic cost c2 in €/MW²h, as ``(c1, c2)``.
    cost: tuple[float, float] = (0.0, 0.0)
    #: Extra data, e.g. ``carrier``, ``p_nom`` (MW), storage ``max_hours`` and efficiencies.
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class Network:
    """A prepared network: components with power bounds over ``time_index``, and lines.

    Raises :class:`ValueError` if a ``p_min`` / ``p_max`` does not have one value per time step,
    or if ``p_min > p_max`` at a step (no power value would be feasible).
    """

    #: One entry per time step of every ``p_min`` / ``p_max`` array.
    time_index: pd.DatetimeIndex
    #: Component id → component.
    components: dict[str, Component]
    #: Bus pairs joined by a line, transformer, link or closed switch.
    lines: list[tuple[str, str]]

    def __post_init__(self) -> None:
        steps = (len(self.time_index),)
        for cid, c in self.components.items():
            if np.shape(c.p_min) != steps or np.shape(c.p_max) != steps:
                raise ValueError(
                    f"component {cid!r}: p_min and p_max need one value per time step "
                    f"({steps[0]})"
                )
            above = np.greater(c.p_min, c.p_max)
            if above.any():
                t = int(np.argmax(above))
                raise ValueError(
                    f"component {cid!r}: p_min > p_max at step {t} "
                    f"({c.p_min[t]} > {c.p_max[t]} MW)"
                )

    def slice(self, start: int, stop: int) -> Network:
        """A copy with time steps ``start`` … ``stop - 1`` (positions in ``time_index``, as in
        Python slicing); components and lines are kept. Raises :class:`ValueError` if no time
        step is left."""
        time_index = self.time_index[start:stop]
        if not len(time_index):
            raise ValueError(f"slice({start}, {stop}) leaves no time step")
        components = {
            cid: replace(
                c,
                p_min=np.array(c.p_min[start:stop], dtype=float),
                p_max=np.array(c.p_max[start:stop], dtype=float),
                params=dict(c.params),
            )
            for cid, c in self.components.items()
        }
        return Network(time_index, components, list(self.lines))


def bridge_lines(pairs, used) -> list[tuple[str, str]]:
    """Lines among the *used* buses (those with components). A path through unused buses (dropped
    by the converters) becomes direct lines between the used buses at its ends, so dropping a
    transit substation does not split the grid."""
    graph = nx.Graph(pairs)
    lines = [(a, b) for a, b in pairs if a in used and b in used]
    bridged = set()
    unused = graph.subgraph(n for n in graph if n not in used)
    for part in nx.connected_components(unused):
        ends = sorted({m for n in part for m in graph[n] if m in used})
        bridged.update(combinations(ends, 2))
    return lines + sorted(bridged)


def connection_graph(network: Network) -> nx.Graph:
    """Component graph: same bus → connected; buses joined by a line → all-to-all."""
    by_bus: dict[str, list[str]] = defaultdict(list)
    for cid, c in network.components.items():
        by_bus[c.bus].append(cid)
    graph = nx.Graph()
    graph.add_nodes_from(network.components)
    for cids in by_bus.values():
        graph.add_edges_from(combinations(cids, 2))
    for a, b in network.lines:
        graph.add_edges_from(product(by_bus[a], by_bus[b]))
    return graph
