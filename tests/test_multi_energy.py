"""MultiEnergyBehavior: failures, switching, couplers and failed solves on monee's default solver."""

from types import SimpleNamespace

import numpy as np
import pytest
from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world
from monee.simulation import TimeseriesData

from mango_energy_environments.base.monee import create_coupled_net, fetch_example_net
from mango_energy_environments.environments.multi_energy import (
    MultiEnergyBehavior,
    coupled_scenario,
)
from mango_energy_environments.environments.restoration import (
    BranchFailureEvent,
    Failure,
)


def contract_behavior(request):
    return coupled_scenario(steps=2)


class Restorer(Agent):
    """Senses at the start of each interval, closes on a failure."""

    def __init__(self):
        super().__init__()
        self.events = []
        self.seen = []

    def on_global_event(self, event):
        self.events.append(event)

    def on_step(self, env, clock, step_size_s):
        k = self.environment.interval_at(clock.time)
        if k is not None and (not self.seen or self.seen[-1] != k):
            self.seen.append(k)
            if self.environment.observe(self.aid, "failed"):
                self.environment.act(self.aid, "switch", 1)


async def _run(behavior, **agents):
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    for name, agent in agents.items():
        world.register(agent, suggested_aid=name, device=name)
    async with world:
        await world.step_until(behavior.steps * behavior.dt_s)
    return behavior


async def test_failure_cuts_off_load_and_is_broadcast():
    behavior = await _run(
        coupled_scenario(fail_at=1, steps=3),
        load_5=Agent(),
        line_4_5=Agent(),
        tie_line=Agent(),
    )
    line = behavior.components["line_4_5"]

    assert not line.active and behavior.failed == ["line_4_5"]
    assert behavior.observe("line_4_5", "is_failed") is True
    assert behavior.observe("tie_line", "is_failed") is False
    assert behavior.unserved["power"] == pytest.approx([0.0, 0.4, 0.4])
    assert behavior.observe("load_5", "served") == 0.0
    assert behavior.observe("load_5", "failed") == ["line_4_5"]
    assert behavior.power["heat_pump"][0] == pytest.approx(-0.1)
    assert behavior.power["heat_pump"][-1] == pytest.approx(0, abs=1e-6)
    assert behavior.heat_deficit[-1] > 0.2
    assert behavior.kpis()["unserved_power_mwh"] == pytest.approx(0.2)


async def test_failures_by_node_name_branch_id_and_custom():
    received = []
    behavior = MultiEnergyBehavior(
        create_coupled_net(),
        steps=1,
        failures=[
            Failure(0.0, node_ids=["bus_5"]),
            Failure(0.0, branch_ids=[(1, 6, 0)], node_ids=[11], custom=received.append),
        ],
    )
    await _run(behavior)

    assert behavior.failed == ["bus_5", "line_1_6", "gas_3"]
    assert received[0] is behavior.monee_net
    assert behavior.unserved["power"] == pytest.approx([0.6])


async def test_closing_the_tie_line_restores_the_load():
    restorer = Restorer()
    behavior = await _run(coupled_scenario(fail_at=1, steps=4), tie_line=restorer)

    assert restorer.events == [BranchFailureEvent(behavior.components["line_4_5"].id)]
    assert restorer.seen == [0, 1, 2, 3]
    assert behavior.observe("tie_line", "on_off") == 1
    assert behavior.unserved["power"] == pytest.approx([0.0, 0.4, 0.0, 0.0])
    assert behavior.kpis()["failed_solves"] == 0.0


async def test_coupler_regulation_changes_heat_and_power():
    behavior = coupled_scenario(fail_at=1, steps=3)
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    world.register(Agent(), suggested_aid="chp", device="chp")
    async with world:
        with pytest.raises(ValueError):
            behavior.act("chp", "schedule", [0.5, 2.0])
        behavior.act("chp", "schedule", [0.5, 0.5, 1.0])
        await world.step_until(3 * behavior.dt_s)

    assert behavior.power["chp"][2] == pytest.approx(2 * behavior.power["chp"][1])
    assert behavior.observe("chp", "heat_mw") == pytest.approx(0.45, abs=0.01)
    assert behavior.heat_deficit[1] > 0.2 and behavior.heat_deficit[2] < 0.1


async def test_failed_solve_keeps_the_last_state_and_counts():
    behavior = coupled_scenario(fail_at=None, steps=3)
    solve = behavior._stepper.step
    behavior._stepper = SimpleNamespace(
        step=lambda dt_h, **kw: (
            SimpleNamespace(failed=True) if behavior.k == 1 else solve(dt_h, **kw)
        )
    )
    await _run(behavior)

    assert behavior.kpis()["failed_solves"] == 1.0
    assert behavior.power["load_2"] == pytest.approx([-0.3, -0.3, -0.3])


async def test_actions_are_checked():
    behavior = coupled_scenario(steps=1)
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    world.register(Agent(), suggested_aid="tie_line", device="tie_line")
    world.register(Agent(), suggested_aid="chp", device="chp")
    async with world:
        with pytest.raises(ValueError, match="switch takes"):
            behavior.act("tie_line", "switch", 0.5)
        with pytest.raises(KeyError):
            behavior.act("tie_line", "regulate", 1.0)
        with pytest.raises(ValueError):
            behavior.act("chp", "regulate", np.int64(2))
    with pytest.raises(KeyError, match="no branch"):
        MultiEnergyBehavior(
            fetch_example_net(), failures=[Failure(0.0, branch_ids=["nope"])]
        )
    short = TimeseriesData()
    short.add_child_series_by_name("load_7", "p_mw", [0.2, 0.2])
    with pytest.raises(ValueError, match="profiles cover 2 of 3"):
        MultiEnergyBehavior(create_coupled_net(), steps=3, profiles=short)


async def test_runs_the_monee_example_net():
    behavior = await _run(MultiEnergyBehavior(fetch_example_net(), steps=1))

    assert behavior.failed_solves == 0
    assert {"CHP-0", "PowerToGas-4-11", "GasToPower-8-1"} <= set(behavior.devices)
    assert set(behavior.devices.values()) == {
        "grid",
        "load",
        "generator",
        "coupler",
        "branch",
    }
    assert behavior.net[0] is not None
