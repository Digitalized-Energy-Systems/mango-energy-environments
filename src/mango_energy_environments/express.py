"""High-level convenience API.

Factory functions that assemble complete simulation worlds from minimal
parameters.

Example::

    from mango_energy_environments import create_restoration_world, fetch_example_net

    net = fetch_example_net()
    world = create_restoration_world(net, solver=None)  # Ipopt: the benchmark is nonlinear
"""

from __future__ import annotations

import random
from typing import Any

import networkx as nx
from mango.simulation.communication import (
    DelayProviderCommunicationSimulation,
    SimpleCommunicationSimulation,
)
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import SimulationWorld, create_world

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
from mango_energy_environments.environments.restoration.multi_energy_monee import (
    RestorationEnvironmentBehavior,
    create_branch_aid,
)

__all__ = [
    # Re-exports from base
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
    # Communication simulation
    "enable_poisson_com_for_monee",
]

_DEFAULT_STATIC_DELAY_S = 0.02


def create_restoration_world(
    monee_net,
    *,
    with_communication: bool = True,
    static_delay_s: float = _DEFAULT_STATIC_DELAY_S,
    seed: int | None = None,
    physics_time_scale: float | None = None,
    physics_interval_s: float | None = None,
    physics_solve_time_limit_s: float | None = None,
    solver: str | None = "gurobi",
) -> SimulationWorld:
    """Create a fully configured :class:`~mango.simulation.world.SimulationWorld`
    for a multi-energy restoration scenario.

    ``energy_flow_cooldown_s`` and ``energy_flow_max_acts`` keep the behavior's defaults.

    Parameters
    ----------
    monee_net:
        A monee :class:`~monee.model.network.Network` instance.
    with_communication:
        When ``True`` (default), install random per-hop communication delays
        based on the physical network topology
        (:func:`enable_poisson_com_for_monee`).
    static_delay_s:
        Static message delay in seconds, used when *with_communication* is
        ``False``.
    seed:
        Seed of the communication delay sampling; ``None`` is not reproducible.
    physics_time_scale:
        Forwarded to :class:`RestorationEnvironmentBehavior`; ``None`` uses 1.0.
    physics_interval_s:
        Forwarded to :class:`RestorationEnvironmentBehavior`; ``None`` keeps the
        behavior's default.
    physics_solve_time_limit_s:
        Forwarded to :class:`RestorationEnvironmentBehavior`; ``None`` keeps the
        behavior's default.
    solver:
        Forwarded to :class:`RestorationEnvironmentBehavior`; it must fit the net's
        formulation: ``"gurobi"`` (default) for mixed-integer ones such as MISOCP, ``None``
        (Ipopt) for monee's default nonlinear one.
    """

    behavior = RestorationEnvironmentBehavior(
        monee_net,
        physics_time_scale=1.0 if physics_time_scale is None else physics_time_scale,
        physics_interval_s=physics_interval_s,
        physics_solve_time_limit_s=physics_solve_time_limit_s,
        solver=solver,
    )
    environment = DefaultEnvironment(behavior=behavior)
    com_sim = SimpleCommunicationSimulation(default_delay_s=static_delay_s)
    world = create_world(
        start_time=0.0, communication_sim=com_sim, environment=environment
    )

    if with_communication:
        enable_poisson_com_for_monee(world, monee_net, seed=seed)

    return world


def create_small_benchmark_restoration_world(**kwargs: Any) -> SimulationWorld:
    """Create a restoration world using the small monee benchmark network; *kwargs* go to
    :func:`create_restoration_world`, ``solver`` defaults to ``None`` (Ipopt)."""
    return create_restoration_world(fetch_example_net(), **{"solver": None, **kwargs})


def create_cigre_benchmark_restoration_world(**kwargs: Any) -> SimulationWorld:
    """Create a restoration world using the CIGRE MV multi-energy benchmark network;
    *kwargs* go to :func:`create_restoration_world`, ``solver`` defaults to ``None`` (Ipopt)."""
    return create_restoration_world(fetch_cigre_net(), **{"solver": None, **kwargs})


def enable_poisson_com_for_monee(
    world: SimulationWorld,
    monee_net,
    *,
    base_delay_per_message: float = _DEFAULT_STATIC_DELAY_S,
    seed: int | None = None,
) -> None:
    """Replace the world's communication simulation with random per-hop delays.

    A message delay is drawn from an exponential distribution with mean
    ``base_delay_per_message * hops`` (the inter-arrival time of a Poisson
    process, hence the name), where *hops* is the shortest-path distance (in
    edges) between the two agents' nodes in the physical network as built, at least 1
    (also for agents at the same node or without a node).

    Branch agent IDs (``"branch-hi-lo"``) are mapped to their higher-numbered
    endpoint node's agent ID for routing distance computation.

    Parameters
    ----------
    world:
        The simulation world to update.
    monee_net:
        The monee network (provides the physical topology).
    base_delay_per_message:
        Mean delay per hop in seconds.
    seed:
        Seed of the delay sampling; ``None`` is not reproducible.
    """
    rng = random.Random(seed)

    def _sample(mean_s: float) -> float:
        return rng.expovariate(1.0 / mean_s) if mean_s > 0 else 0.0

    node_of: dict[str, Any] = {}
    for node in monee_net.nodes:
        node_of[node.tid] = node.id
        for child in monee_net.childs_by_ids(node.child_ids):
            node_of[child.tid] = node.id
    for branch in monee_net.branches:
        node_of[create_branch_aid(branch.id)] = max(branch.id[0], branch.id[1])
    hops = dict(nx.all_pairs_shortest_path_length(monee_net.graph))

    def _delay(sender: str | None, receiver: str) -> float:
        s, r = node_of.get(sender), node_of.get(receiver)
        n = 1 if s is None or r is None or s == r else hops.get(s, {}).get(r, 1)
        return _sample(base_delay_per_message * n)

    class _DelayPerPair(dict):
        # mango asks ``(sender, receiver) in d`` then calls ``d[key]()``; answering every pair
        # lazily also covers agents registered after this call
        def __contains__(self, key) -> bool:
            return True

        def __missing__(self, key):
            return lambda: _delay(*key)

    sim = DelayProviderCommunicationSimulation(
        default_delay_s_provider=lambda: _sample(base_delay_per_message)
    )
    sim.delay_s_directed_edge_dict = (
        _DelayPerPair()
    )  # the constructor drops an empty mapping
    world.communication_sim = sim
