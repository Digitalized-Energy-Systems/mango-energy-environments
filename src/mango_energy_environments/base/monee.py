"""Monee integration utilities."""

from __future__ import annotations

import monee
import monee.express as mx
import networkx as nx
from monee.model.core import lower as _lower
from monee.model.core import upper as _upper
from monee.network import mes


def energyflow(monee_net, solver="gurobi"):
    """Run steady-state energy flow on *monee_net* and return the result object.

    The returned result object exposes ``.network`` to access the post-flow
    network state. *solver* must fit the net's formulation: ``"gurobi"`` (default) for
    mixed-integer ones such as monee's MISOCP, ``None`` (Ipopt) for monee's default
    nonlinear one, which the bundled benchmark nets use.

    ``exclude_unconnected_nodes=True`` keeps the problem feasible after a
    failure that severs a component: without it, monee assembles
    equations for the disconnected component too and the solver returns
    "infeasible" while leaving ``regulation`` at the constructor default
    of 1.0 — which the served-fraction metric then reads as "everything
    served".
    """

    return monee.run_energy_flow(
        monee_net,
        solver=solver,
        exclude_unconnected_nodes=True,
    )


def create_physics_stepper(
    monee_net,
    *,
    solve_time_limit_s: float | None = None,
    max_history: int = 2,
    solver="gurobi",
    **stepper_kwargs,
):
    """Build the persistent :class:`monee.Stepper` that drives the environment's
    physics solves.

    The stepper works directly on *monee_net* (``copy_base=False``) so agent
    setpoint writes and failure deactivations on the live net are picked up by
    the next step without an override channel; each step still solves on a
    per-step network copy and pushes the solved state into the shared
    ``StepState``, which is what activates monee's inter-step dynamics
    (gas linepack, lumped thermal capacitance, storage SoC).

    Backend selection: a net carrying an ``islanding_config`` solves on
    monee's native gurobipy backend — the islanding extension's indicator
    constraints are bilinear (binary x continuous), which Ipopt cannot handle.
    Plain nets solve with *solver*.

    ``on_step_error="skip"`` keeps temporal integration conservative: a failed
    step's interval is carried into the next successful solve instead of being
    silently dropped.

    *solver* selects the backend for nets without ``islanding_config``. It must fit the
    net's formulation: ``"gurobi"`` for mixed-integer ones such as monee's MISOCP,
    ``None`` (monee's default, Ipopt, no licence needed) for monee's default nonlinear
    formulation, which the bundled benchmark nets use and Gurobi cannot solve.
    *stepper_kwargs* go to :class:`monee.Stepper` (e.g. ``timeseries_data``).
    """
    common: dict = {
        "copy_base": False,
        "on_step_error": "skip",
        "max_history": max_history,
        "simulation": True,
        "exclude_unconnected_nodes": True,
        **stepper_kwargs,
    }
    if getattr(monee_net, "islanding_config", None) is not None:
        from monee.solver.gurobipy import GurobipySolver

        params: dict = {}
        if solve_time_limit_s is not None:
            params["TimeLimit"] = float(solve_time_limit_s)
        return monee.Stepper(monee_net, solver=GurobipySolver(params=params), **common)
    return monee.Stepper(monee_net, solver=solver, **common)


def upper(var_or_const):
    """Return the upper bound of a monee ``Var``, or the value itself for constants."""

    return _upper(var_or_const)


def lower(var_or_const):
    """Return the lower bound of a monee ``Var``, or the value itself for constants."""

    return _lower(var_or_const)


def edge_centrality(net) -> dict:
    """Compute edge betweenness centrality on the monee network graph.

    Returns a dict mapping ``(u, v)`` edge tuples to centrality scores.
    """
    return nx.edge_betweenness_centrality(net.graph)


def connected_components(net) -> list[set]:
    """Return a list of sets of node IDs, one per connected component."""
    return list(nx.connected_components(net.graph))


def _create_monee_bench():

    return mes.create_monee_benchmark_net()


def _create_mv_multi_cigre():

    return mes.create_mv_multi_cigre()


def fetch_example_net():
    """Return the small monee benchmark multi-energy network."""
    return _create_monee_bench()


def fetch_cigre_net():
    """Return the MV CIGRE multi-energy benchmark network."""
    return _create_mv_multi_cigre()


def create_coupled_net():
    """Small coupled power, gas and heat network: the scenario of the multi-energy environment.

    Power (20 kV): feeder ``bus_0`` … ``bus_5`` and a branch ``bus_1``-``bus_6``-``bus_7``,
    lines ``line_<a>_<b>``, external grid ``power_grid`` at ``bus_0``, loads ``load_2``,
    ``load_3``, ``load_4`` (0.3 MW each), ``load_5`` (0.4 MW), ``load_7`` (0.2 MW), and the
    normally open ``tie_line`` from ``bus_7`` to ``bus_5``.
    Gas: ``gas_0`` … ``gas_3``, pipes ``gas_pipe_<a>_<b>``, ``gas_grid`` at ``gas_0``,
    ``gas_load_1`` and ``gas_load_2`` (0.01 kg/s each).
    Heat: supply ring ``supply_0`` … ``supply_2`` and return ring ``return_0`` … ``return_2``
    (pipes ``supply_pipe_<a>_<b>``, ``return_pipe_<b>_<a>``), consumers ``heat_load_0``
    (0.2 MW), ``heat_load_1`` and ``heat_load_2`` (0.15 MW each), bypasses ``bypass``
    (``supply_0``-``return_0``) and ``bypass_2`` (``supply_2``-``return_2``), and ``heat_grid``
    at ``return_0``, which pins 330 K and covers any heat deficit. Every single node or branch
    failure solves; both bypasses failing together leaves the heat network without a solution.
    Couplers: ``heat_pump`` at ``bus_5`` (0.3 MW heat, COP 3) and ``chp`` at ``bus_3`` and
    ``gas_3`` (1 MW gas at full output: 0.35 MW electric, 0.45 MW heat), running at half output.
    """
    net = mx.create_multi_energy_network()
    line = {"length_m": 500, "r_ohm_per_m": 1e-4, "x_ohm_per_m": 1e-4}
    bus = [mx.create_bus(net, base_kv=20, name=f"bus_{i}") for i in range(8)]
    for a, b in [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (1, 6), (6, 7)]:
        mx.create_line(net, bus[a], bus[b], name=f"line_{a}_{b}", **line)
    mx.create_line(net, bus[7], bus[5], name="tie_line", on_off=0, **line)
    mx.create_ext_power_grid(net, bus[0], name="power_grid")
    for i, p_mw in [(2, 0.3), (3, 0.3), (4, 0.3), (5, 0.4), (7, 0.2)]:
        mx.create_power_load(net, bus[i], p_mw=p_mw, q_mvar=0.0, name=f"load_{i}")

    gas = [mx.create_gas_junction(net, name=f"gas_{i}") for i in range(4)]
    for a in range(3):
        mx.create_gas_pipe(
            net, gas[a], gas[a + 1], 0.15, 500, name=f"gas_pipe_{a}_{a + 1}"
        )
    mx.create_gas_ext_grid(net, gas[0], name="gas_grid")
    for i in (1, 2):
        mx.create_sink(net, gas[i], mass_flow_kgs=0.01, name=f"gas_load_{i}")

    supply = [mx.create_water_junction(net, name=f"supply_{i}") for i in range(3)]
    ret = [mx.create_water_junction(net, name=f"return_{i}") for i in range(3)]
    for a, b in [(0, 1), (1, 2), (0, 2)]:
        mx.create_water_pipe(
            net, supply[a], supply[b], 0.1, 300 * (b - a), name=f"supply_pipe_{a}_{b}"
        )
        mx.create_water_pipe(
            net, ret[b], ret[a], 0.1, 300 * (b - a), name=f"return_pipe_{b}_{a}"
        )
    # fixed-flow consumers and couplers over-determine a closed loop without a bypass;
    # the rings and the second bypass keep a solution after any single pipe failure
    mx.create_water_pipe(net, supply[0], ret[0], 0.1, 50, name="bypass")
    mx.create_water_pipe(net, supply[2], ret[2], 0.03, 50, name="bypass_2")
    mx.create_water_ext_grid(net, ret[0], t_k=330, name="heat_grid")
    for i, q_mw in enumerate((0.2, 0.15, 0.15)):
        mx.create_heat_exchanger(
            net, supply[i], ret[i], q_mw=q_mw, name=f"heat_load_{i}"
        )

    mx.create_p2h(
        net,
        power_node_id=bus[5],
        cold_node_id=ret[0],
        hot_node_id=supply[0],
        heat_energy_mw=0.3,
        diameter_m=0.1,
        efficiency=3.0,
        name="heat_pump",
    )
    mx.create_chp(
        net,
        power_node_id=bus[3],
        cold_node_id=ret[0],
        hot_node_id=supply[0],
        gas_node_id=gas[3],
        diameter_m=0.1,
        efficiency_power=0.35,
        efficiency_heat=0.45,
        mass_flow_setpoint_kgs=0.0236,
        regulation=0.5,
        name="chp",
    )
    return net


def solve_load_shedding_optimization(
    net,
    bound_vm: tuple[float, float] = (0.9, 1.1),
    bound_t: tuple[float, float] = (0.95, 1.05),
    bound_pressure: tuple[float, float] = (0.9, 2.0),
):
    """Solve load-shedding optimisation with tight operational bounds; external grids are
    unconstrained."""

    return monee.solve_load_shedding_problem(
        net, bounds_vm=bound_vm, bounds_t=bound_t, bounds_pressure=bound_pressure
    )


def solve_load_shedding_optimization_relaxed(net):
    """Solve load-shedding optimisation with very relaxed bounds.

    Useful as a feasibility check or warm-start for tighter formulations.
    """

    return solve_load_shedding_optimization(net, (0.5, 1.5), (0.5, 1.5), (0.5, 1.5))


def calc_general_resilience_performance(net, inv: bool = True) -> tuple:
    """Curtailed ``(power, heat, gas)`` demand of the solved *net* in MW.

    With *inv* (default) the three values are negated, so higher means better resilience.
    """

    return monee.problem.calc_general_resilience_performance(net, inv=inv)
