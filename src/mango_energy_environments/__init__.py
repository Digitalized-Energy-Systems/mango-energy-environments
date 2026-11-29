"""mango-energy-environments.

Energy system simulation environments for **mango-agents**.

Every environment implements :class:`~mango_energy_environments.contract.EnergyBehavior`:
it declares its entity kinds, observations, actions, events and KPIs in ``info`` and lists
the bindable components with ``entities()``. Agents observe and act through their
:class:`Port` (``agent.port``).

**Networks** – :mod:`~mango_energy_environments.network`
    The pandapower and monee environments run their backend's networks as they are
    (``load_simbench``, ``load_oberrhein`` add grids with profiles). The copper plate runs a
    backend-neutral :class:`Network`, converted (``from_pypsa``, ``from_pandapower``) and
    prepared (``drop_unusable_units``, ``add_quadratic_cost``, ``set_storage_defaults``).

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

**Interval environments** – :class:`IntervalBehavior`
    Settle the world interval by interval with one shared vocabulary:
    :class:`PowerFlowBehavior` (pandapower AC power flow), :class:`MultiEnergyBehavior`
    (monee, no Gurobi), :class:`EVFleetBehavior` (EVs in mango's ``Area2D``) and
    :class:`FeederBehavior` (device models and an optional exchange).

Quick start::

    from mango_energy_environments import (
        create_restoration_world,
        fetch_example_net,
    )

    net = fetch_example_net()
    world = create_restoration_world(net, solver=None)  # Ipopt for monee's nonlinear nets
"""

from mango_energy_environments.base.monee import (
    calc_general_resilience_performance,
    connected_components,
    create_coupled_net,
    edge_centrality,
    energyflow,
    fetch_cigre_net,
    fetch_example_net,
    lower,
    solve_load_shedding_optimization,
    solve_load_shedding_optimization_relaxed,
    upper,
)
from mango_energy_environments.contract import (
    EnergyBehavior,
    Entity,
    EnvInfo,
    Kind,
    Port,
    Quantity,
    install_agents,
)
from mango_energy_environments.environments.copper_plate import CopperPlateBehavior
from mango_energy_environments.environments.ev_mobility import EVFleetBehavior
from mango_energy_environments.environments.feeder import FeederBehavior
from mango_energy_environments.environments.interval import IntervalBehavior
from mango_energy_environments.environments.multi_energy import (
    MultiEnergyBehavior,
    coupled_scenario,
)
from mango_energy_environments.environments.power_flow import PowerFlowBehavior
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
    timeseries_from_profiles,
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
    add_quadratic_cost,
    connection_graph,
    drop_unusable_units,
    from_pandapower,
    from_pypsa,
    keep_buses,
    load_network,
    load_oberrhein,
    load_simbench,
    save_network,
    set_storage_defaults,
    to_pandapower,
)

__all__ = [
    # Contract
    "EnergyBehavior",
    "Entity",
    "EnvInfo",
    "Kind",
    "Port",
    "Quantity",
    "install_agents",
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
    "timeseries_from_profiles",
    # Copper plate
    "CopperPlateBehavior",
    # Interval environments
    "IntervalBehavior",
    "FeederBehavior",
    "PowerFlowBehavior",
    "MultiEnergyBehavior",
    "coupled_scenario",
    "EVFleetBehavior",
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
    "set_storage_defaults",
    "keep_buses",
    "to_pandapower",
    "save_network",
    "load_network",
    "load_simbench",
    "load_oberrhein",
    # Monee utilities
    "energyflow",
    "upper",
    "lower",
    "edge_centrality",
    "connected_components",
    "fetch_example_net",
    "fetch_cigre_net",
    "create_coupled_net",
    "solve_load_shedding_optimization",
    "solve_load_shedding_optimization_relaxed",
    "calc_general_resilience_performance",
    # World factories
    "create_restoration_world",
    "create_small_benchmark_restoration_world",
    "create_cigre_benchmark_restoration_world",
    "enable_poisson_com_for_monee",
]
