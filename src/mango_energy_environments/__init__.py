"""mango-energy-environments
============================

Energy system simulation environments for **mango-agents**.

**Networks** – :mod:`~mango_energy_environments.network`
    Environment-independent: a source network (PyPSA, pandapower / SimBench) is converted
    (``from_pypsa``, ``from_pandapower``) and prepared (``drop_unusable_units``, ``add_quadratic_cost``,
    ``add_co2_price``, ``set_storage_defaults``) into a :class:`Network` that environments run from.

**Communication** – :mod:`~mango_energy_environments.communication`
    ``RetransmitCommunication``: mango message loss with resend (TCP-like) instead of drop.

Environments:

**Copper plate** – :mod:`~mango_energy_environments.environments.copper_plate`
    Runs a prepared :class:`Network` without physics (pool balance per time step).

**Restoration** – :mod:`~mango_energy_environments.environments.restoration`
    Integrates a *monee* multi-energy network into a mango
    :class:`~mango.simulation.world.SimulationWorld`.  Manages energy-flow
    computation, scheduled failures, and per-agent observer/action wiring.

**Scheduling** – :mod:`~mango_energy_environments.environments.scheduling`
    Integrates a *pandapower* power network into mango.  Replays timeseries
    data on the simulation clock.

Quick start::

    from mango_energy_environments import (
        create_restoration_world,
        fetch_example_net,
    )

    net = fetch_example_net()
    world = create_restoration_world(net)
"""

from mango_energy_environments.base.monee import (
    calc_general_resilience_performance,
    connected_components,
    edge_centrality,
    energyflow,
    fetch_cigre_net,
    fetch_example_net,
    lower,
    solve_load_shedding_optimization,
    solve_load_shedding_optimization_relaxed,
    upper,
)
from mango_energy_environments.communication import RetransmitCommunication
from mango_energy_environments.environments.copper_plate import CopperPlateBehavior
from mango_energy_environments.environments.restoration import (
    BranchFailureEvent,
    CustomFailureEvent,
    Failure,
    NodeFailureEvent,
    RestorationEnvironmentBehavior,
    apply_failures,
    create_branch_aid,
    on_branch_failure,
    on_custom_failure,
    on_node_failure,
    schedule_failure,
    topology_based_on_grid,
    topology_based_on_grid_groups,
    topology_based_on_sector_grid,
)
from mango_energy_environments.environments.scheduling import (
    ComponentRef,
    PowerSystemsBehavior,
    PowerUpdateInfo,
    calculate_initial_time,
    get_components_by_type,
    get_possible_components,
)
from mango_energy_environments.express import (
    create_cigre_benchmark_restoration_world,
    create_restoration_world,
    create_small_benchmark_restoration_world,
    enable_poisson_com_for_monee,
)
from mango_energy_environments.network import (
    LOAD,
    RENEWABLE,
    STORAGE,
    THERMAL,
    Component,
    Network,
    add_co2_price,
    add_quadratic_cost,
    connection_graph,
    drop_unusable_units,
    from_pandapower,
    from_pypsa,
    keep_buses,
    load_network,
    load_simbench,
    save_network,
    set_storage_defaults,
    to_pandapower,
)

__all__ = [
    # Restoration
    "Failure",
    "BranchFailureEvent",
    "NodeFailureEvent",
    "CustomFailureEvent",
    "RestorationEnvironmentBehavior",
    "schedule_failure",
    "apply_failures",
    "on_branch_failure",
    "on_node_failure",
    "on_custom_failure",
    "create_branch_aid",
    "topology_based_on_grid",
    "topology_based_on_grid_groups",
    "topology_based_on_sector_grid",
    # Scheduling
    "PowerUpdateInfo",
    "ComponentRef",
    "PowerSystemsBehavior",
    "calculate_initial_time",
    "get_possible_components",
    "get_components_by_type",
    # Copper plate
    "CopperPlateBehavior",
    # Communication (2026-12-04 D-400: resend next to mango's drop model)
    "RetransmitCommunication",
    # Networks (source → from_<source> → prepare → Network)
    "THERMAL",
    "RENEWABLE",
    "LOAD",
    "STORAGE",
    "Component",
    "Network",
    "connection_graph",
    "from_pandapower",
    "from_pypsa",
    "drop_unusable_units",
    "add_quadratic_cost",
    "add_co2_price",
    "set_storage_defaults",
    "keep_buses",
    "to_pandapower",
    "save_network",
    "load_network",
    "load_simbench",
    # Monee utilities
    "energyflow",
    "upper",
    "lower",
    "edge_centrality",
    "connected_components",
    "fetch_example_net",
    "fetch_cigre_net",
    "solve_load_shedding_optimization",
    "solve_load_shedding_optimization_relaxed",
    "calc_general_resilience_performance",
    # World factories
    "create_restoration_world",
    "create_small_benchmark_restoration_world",
    "create_cigre_benchmark_restoration_world",
    "enable_poisson_com_for_monee",
]
