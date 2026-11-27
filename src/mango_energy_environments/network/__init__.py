"""Network sources and the copper plate's backend-neutral :class:`Network`.

``load_simbench`` and ``load_oberrhein`` return pandapower grids with profiles, which the
pandapower environments run as they are. The copper plate runs a :class:`Network`: source →
``from_<source>`` → ``prepare`` → Network.
"""

from .io import load_network, save_network
from .model import (
    LOAD,
    RENEWABLE,
    STORAGE,
    THERMAL,
    Component,
    Network,
    connection_graph,
)
from .oberrhein import load_oberrhein
from .pandapower import from_pandapower, to_pandapower
from .prepare import add_quadratic_cost, drop_unusable_units, set_storage_defaults
from .pypsa import from_pypsa, keep_buses
from .simbench import load_simbench

__all__ = [
    "THERMAL",
    "RENEWABLE",
    "LOAD",
    "STORAGE",
    "Component",
    "Network",
    "connection_graph",
    "drop_unusable_units",
    "add_quadratic_cost",
    "set_storage_defaults",
    "from_pypsa",
    "keep_buses",
    "from_pandapower",
    "load_simbench",
    "load_oberrhein",
    "to_pandapower",
    "save_network",
    "load_network",
]
