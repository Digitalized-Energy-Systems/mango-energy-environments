"""Restoration environment on monee's default solver (Ipopt), no stubbed physics."""

from __future__ import annotations

import math

import pytest
from mango import Role, RoleAgent

import mango_energy_environments.environments.restoration.multi_energy_monee as restoration
from mango_energy_environments import (
    BranchFailureEvent,
    Failure,
    Port,
    create_cigre_benchmark_restoration_world,
    create_small_benchmark_restoration_world,
    fetch_example_net,
    install_agents,
    solve_load_shedding_optimization,
    solve_load_shedding_optimization_relaxed,
)

# branches[2] of the benchmark net islands 10 + 20 + 20 MW of load
ISLANDED_MW = 50.0


class _Watcher(Role):
    def __init__(self, world, load):
        super().__init__()
        self.world, self.load, self.seen = world, load, []

    def on_global_event(self, event):
        if isinstance(event, BranchFailureEvent):
            behavior = self.world.environment.behavior
            self.seen.append(
                (
                    self.world.clock.time,
                    behavior.observe(self.load)["regulation"],
                    behavior.kpis()["curtailed_power_mw"],
                )
            )


def _world(**kwargs):
    world = create_small_benchmark_restoration_world(seed=0, **kwargs)
    behavior = world.environment.behavior
    load = next(
        c.tid for c in behavior.net.childs if type(c.model).__name__ == "PowerLoad"
    )
    watcher = _Watcher(world, load)

    def make_agent(entity):
        if entity.kind == "branch":
            return None
        agent = RoleAgent()
        if entity.aid == "node-0":
            agent.add_role(watcher)
        return agent

    install_agents(world, make_agent)
    return world, behavior, load, watcher


async def test_failure_fires_at_its_time_and_its_curtailment_is_solved():
    world, behavior, load, watcher = _world()
    async with world:
        assert behavior.kpis()["curtailed_power_mw"] == 0.0
        behavior.schedule_failure(
            world, Failure(delay_s=2.5, branch_ids=[behavior.net.branches[2].id])
        )
        await world.step_until(10.0)

    assert watcher.seen == [(2.5, 0.0, ISLANDED_MW)]
    assert behavior.kpis() == {
        "curtailed_power_mw": ISLANDED_MW,
        "curtailed_heat_mw": 0.0,
        "curtailed_gas_mw": 0.0,
        "physics_solves_failed": 0.0,
    }


async def test_kpis_are_nan_while_the_solve_fails(monkeypatch):
    class _FailingStepper:
        def step(self, dt_h):
            return type("Step", (), {"failed": True})()

    monkeypatch.setattr(
        restoration, "create_physics_stepper", lambda net, **_: _FailingStepper()
    )
    world, behavior, *_ = _world()
    async with world:
        behavior.schedule_failure(
            world, Failure(delay_s=1.0, branch_ids=[behavior.net.branches[2].id])
        )
        await world.step_until(5.0)

    kpis = behavior.kpis()
    assert all(
        math.isnan(kpis[k])
        for k in ("curtailed_power_mw", "curtailed_heat_mw", "curtailed_gas_mw")
    )
    assert kpis["physics_solves_failed"] == 2.0
    assert behavior.observe("node-0")["solve_ok"] is False
    assert behavior.observe("unbound", "solve_ok") is False


async def test_a_failed_first_solve_logs_the_solver_hint(monkeypatch, caplog):
    class _FailingStepper:
        def step(self, dt_h):
            return type("Step", (), {"failed": True})()

    monkeypatch.setattr(
        restoration, "create_physics_stepper", lambda net, **_: _FailingStepper()
    )
    world, *_ = _world(solver="gurobi")
    async with world:
        pass

    assert "solver=None" in caplog.text


async def test_action_bounds_hold_for_keyword_and_nan_values():
    world, behavior, load, _ = _world()
    q_unit = next(c.tid for c in behavior.net.childs if hasattr(c.model, "q_mvar"))
    async with world:
        port = world[load].port
        for bad in (1.7, float("nan")):
            with pytest.raises(ValueError):
                port.act("regulate", regulation_factor=bad)
            with pytest.raises(ValueError):
                port.act("regulate", bad)
        with pytest.raises(ValueError):
            world[q_unit].port.act("set_q", float("nan"))
        port.act("regulate", regulation_factor=0.5)


async def test_physics_interval_keeps_solving_in_a_quiet_world():
    world, behavior, *_ = _world(physics_interval_s=2.0)
    async with world:
        await world.step_until(10.0)

    assert world.clock.time == 10.0
    assert behavior._physics_solves_ok == 5  # t = 0, 2, 4, 6, 8


@pytest.mark.parametrize(
    "solve",
    [solve_load_shedding_optimization, solve_load_shedding_optimization_relaxed],
)
def test_load_shedding_baselines_solve(solve):
    assert solve(fetch_example_net()).success


@pytest.mark.parametrize(
    ("failure", "curtailed_power_mw"),
    [
        (Failure(1.0, node_ids=[3]), 40.0),
        (Failure(1.0, node_ids=[1]), 50.0),  # power port of the CHP
        (Failure(1.0, node_ids=[31]), 0.0),  # control node of the CHP
        (Failure(1.0, branch_ids=[(31, 1, 0)]), 0.0),  # inside the CHP
        (Failure(1.0, branch_ids=[(28, 29, 0)]), 0.0),  # cuts the CHP's heat return off
    ],
)
async def test_node_and_coupler_failures_solve(failure, curtailed_power_mw):
    world, behavior, *_ = _world()
    async with world:
        behavior.schedule_failure(world, failure)
        await world.step_until(2.0)

    assert behavior.kpis()["physics_solves_failed"] == 0.0
    assert behavior.kpis()["curtailed_power_mw"] == pytest.approx(curtailed_power_mw)


async def test_a_feeder_head_failure_islanding_the_chp_solves():
    world = create_cigre_benchmark_restoration_world(seed=0)
    behavior = world.environment.behavior
    async with world:
        behavior.schedule_failure(world, Failure(1.0, branch_ids=[(1, 2, 0)]))
        await world.step_until(2.0)

    assert behavior.kpis()["physics_solves_failed"] == 0.0
    assert not behavior.net.compounds[0].active


class _ShedOnFailure(Role):
    def on_global_event(self, event):
        self.context.service_of_type(Port).act("regulate", 0.0)


async def test_an_action_after_the_last_event_is_solved():
    world = create_small_benchmark_restoration_world(seed=0)
    behavior = world.environment.behavior

    def make_agent(entity):
        if entity.aid != "child-2":  # the 10 MW load
            return None
        agent = RoleAgent()
        agent.add_role(_ShedOnFailure())
        return agent

    install_agents(world, make_agent)
    async with world:
        behavior.schedule_failure(world, Failure(2.0, branch_ids=[(1, 5, 0)]))
        await world.step_until(10.0)

    assert behavior.kpis()["curtailed_power_mw"] == 10.0


async def test_fixed_steps_sample_the_kpis_and_fire_failures_at_a_step_start():
    world, behavior, *_ = _world()
    samples = []
    async with world:
        behavior.schedule_failure(
            world, Failure(delay_s=2.5, branch_ids=[behavior.net.branches[2].id])
        )
        for _ in range(5):
            await world.step(step_size_s=1.0)
            samples.append((world.clock.time, behavior.kpis()["curtailed_power_mw"]))

    assert samples == [(1.0, 0.0), (2.0, 0.0), (3.0, 0.0), (4.0, 50.0), (5.0, 50.0)]
