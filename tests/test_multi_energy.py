"""MultiEnergyBehavior: failures, switching, couplers and failed solves on monee's default solver."""

import warnings
from types import SimpleNamespace

import numpy as np
import pytest
from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world
from monee import ResultWarning
from monee.simulation import TimeseriesData

from mango_energy_environments.base.monee import (
    create_coupled_net,
    fetch_cigre_net,
    fetch_example_net,
)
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
        k = self.port.observe("interval")
        if k is not None and (not self.seen or self.seen[-1] != k):
            self.seen.append(k)
            if self.port.observe("failed"):
                self.port.act("switch", 1)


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
    assert behavior.power["heat_pump"][-1] == 0.0
    assert behavior.observe("heat_pump", "served") == 0.0
    assert behavior.observe("chp", "served") == 0.5
    assert behavior.heat_deficit[-1] > 0.2
    assert behavior.kpis()["unserved_power_mwh"] == pytest.approx(0.2)
    assert [w.category for w in behavior.warnings[1]] == ["pruned"]
    assert behavior.kpis()["flagged_solves"] == 0.0


class ReactOnFailure(Agent):
    """Records what it sees when the failure event arrives and schedules the CHP from then on."""

    def on_global_event(self, event):
        self.seen = (self.port.observe("interval"), self.port.observe("net"))
        self.port.act("schedule", [1.0, 0.2])


async def test_a_failure_event_arrives_after_its_interval_is_recorded():
    agent = ReactOnFailure()
    behavior = await _run(coupled_scenario(fail_at=1, steps=4), chp=agent)

    assert agent.seen == (2, behavior.net[1])
    regulation = [p / behavior.power["chp"][0] for p in behavior.power["chp"]]
    assert regulation == pytest.approx([1.0, 1.0, 2.0, 0.4])


async def test_schedule_takes_any_iterable_and_rejects_a_single_value():
    behavior = coupled_scenario(steps=3)
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    with warnings.catch_warnings():
        warnings.simplefilter(
            "error"
        )  # the device name's own binding is no second agent
        world.register(Agent(), suggested_aid="chp-agent", device="chp")
    behavior.act("chp", "schedule", (v for v in [0.5, 1.0]))
    assert behavior._plans["chp"] == {0: 0.5, 1: 1.0}
    with pytest.raises(ValueError):
        behavior.act("chp", "schedule", 0.5)
    assert behavior._plans["chp"] == {0: 0.5, 1: 1.0}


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


async def test_failed_solve_is_recorded_as_unknown():
    behavior = coupled_scenario(fail_at=2, steps=3)
    solve = behavior._stepper.step
    behavior._stepper = SimpleNamespace(
        step=lambda dt_h, **kw: (
            SimpleNamespace(failed=True, error=RuntimeError("diverged"))
            if behavior.k == 1
            else solve(dt_h, **kw)
        )
    )
    await _run(behavior)

    kpis = behavior.kpis()
    assert kpis["failed_solves"] == 1.0
    assert np.isnan(kpis["served_share"]) and np.isnan(kpis["unserved_power_mwh"])
    assert behavior.power["load_2"] == pytest.approx([-0.3, np.nan, -0.3], nan_ok=True)
    assert np.isnan(behavior.unserved["heat"][1]) and np.isnan(behavior.demand[1])
    assert [w.category for w in behavior.warnings[1]] == ["failed"]
    assert "solved_share" not in kpis
    skipped = behavior.kpis(skip_failed=True)
    assert skipped["unserved_power_mwh"] == pytest.approx(0.1)
    assert skipped["served_share"] == pytest.approx(
        1 - 0.4 / (2 * (1.5 + 0.5 + 0.84)), rel=0.01
    )
    assert skipped["solved_share"] == pytest.approx(2 / 3)
    assert skipped["failed_solves"] == 1.0


async def test_heat_network_solve_failure_is_not_served():
    behavior = await _run(
        MultiEnergyBehavior(
            create_coupled_net(),
            steps=2,
            failures=[Failure(900, branch_ids=["bypass", "bypass_2"])],
        ),
        heat_load_0=Agent(),
    )

    kpis = behavior.kpis()
    assert kpis["failed_solves"] == 1.0
    assert np.isnan(kpis["served_share"]) and np.isnan(kpis["unserved_heat_mwh"])
    assert behavior.observe("heat_load_0", "state") is None
    assert np.isnan(behavior.observe("heat_load_0", "power"))


async def test_node_failure_stops_the_couplers_at_the_node():
    behavior = await _run(
        MultiEnergyBehavior(
            create_coupled_net(), steps=1, failures=[Failure(0.0, node_ids=["bus_5"])]
        ),
        load_5=Agent(),
    )

    assert behavior.power["heat_pump"] == [0.0]
    assert behavior._last["heat_pump"]["heat_mw"] == 0.0
    assert behavior.heat_deficit[0] == pytest.approx(0.275, abs=0.01)
    assert behavior.observe("load_5", "vm_pu") is None


@pytest.mark.parametrize(
    "failure",
    [
        {"node_ids": ["gas_1"]},
        {"node_ids": ["bus_2"]},
        {"branch_ids": ["line_0_1"]},
        {"branch_ids": ["line_2_3"]},
        {"node_ids": ["supply_0"]},
        {"branch_ids": ["supply_pipe_0_1"]},
        {"branch_ids": ["bypass"]},
        {"branch_ids": ["return_pipe_1_0"]},
    ],
)
async def test_single_failures_solve(failure):
    behavior = await _run(
        MultiEnergyBehavior(
            create_coupled_net(), steps=1, failures=[Failure(0.0, **failure)]
        )
    )

    assert behavior.failed_solves == 0


async def test_failed_node_takes_its_branches_and_units_out():
    behavior = await _run(
        MultiEnergyBehavior(
            create_coupled_net(), steps=1, failures=[Failure(0.0, node_ids=["bus_2"])]
        ),
        line_1_2=Agent(),
        load_2=Agent(),
    )

    assert behavior.failed == ["bus_2"]
    assert behavior.observe("line_1_2", "is_failed") is True
    assert behavior.unserved["power"] == pytest.approx([1.3])
    assert behavior.power["heat_pump"] == [0.0] and behavior.power["chp"] == [0.0]


async def test_cigre_node_failure_solves():
    behavior = await _run(
        MultiEnergyBehavior(
            fetch_cigre_net(), steps=1, failures=[Failure(0.0, node_ids=["Bus 9"])]
        )
    )

    assert behavior.failed_solves == 0


async def test_cut_off_consumer_has_no_temperature():
    behavior = await _run(
        MultiEnergyBehavior(
            create_coupled_net(),
            steps=1,
            failures=[Failure(0.0, branch_ids=["supply_pipe_1_2", "supply_pipe_0_2"])],
        ),
        heat_load_1=Agent(),
        heat_load_2=Agent(),
    )

    assert behavior.failed_solves == 0
    assert behavior.observe("heat_load_2", "t_k") is None
    assert behavior.observe("heat_load_1", "t_k") > 300


async def test_couplers_report_gas_use_and_nodes():
    names = ("chp", "heat_pump", "load_5", "line_4_5")
    behavior = await _run(
        coupled_scenario(fail_at=None, steps=1), **{n: Agent() for n in names}
    )

    assert behavior.observe("chp", "gas_mw") == pytest.approx(-0.5, rel=0.01)
    assert behavior.observe("chp", "state")["gas_mass_flow_kgs"] == pytest.approx(
        0.0118
    )
    assert behavior.observe("heat_pump", "gas_mw") == 0.0
    assert behavior.observe("load_5", "params")["node"] == "bus_5"
    assert {
        k: v for k, v in behavior.observe("line_4_5", "params").items() if "node" in k
    } == {"from_node": "bus_4", "to_node": "bus_5"}
    chp = behavior.observe("chp", "params")
    assert (chp["power_node"], chp["gas_node"]) == ("bus_3", "gas_3")
    assert (chp["cold_node"], chp["hot_node"]) == ("return_0", "supply_0")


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
    behavior = await _run(MultiEnergyBehavior(fetch_example_net(), steps=2))

    assert behavior.failed_solves == 0
    assert "temperature" in {w.category for w in behavior.warnings[1]}
    assert behavior.kpis()["flagged_solves"] == 0.0
    behavior.warnings[1].append(ResultWarning("bound_active", "new", "Junction(3)"))
    assert behavior.kpis()["flagged_solves"] == 1.0
    assert {"CHP-0", "PowerToGas-4-11", "GasToPower-8-1"} <= set(behavior.devices)
    assert set(behavior.devices.values()) == {
        "grid",
        "load",
        "generator",
        "coupler",
        "branch",
    }
    assert behavior.net[0] is not None


async def test_experiment_reads_devices_and_node_states_by_name():
    behavior = coupled_scenario(fail_at=1, steps=2)
    assert behavior.observe("load_5", "params")["node"] == "bus_5"
    await _run(behavior)

    assert behavior.observe("load_5", "served") == 0.0
    vm, t_k = behavior.node_state["vm_pu"], behavior.node_state["t_k"]
    assert vm["bus_5"][0] == pytest.approx(1.0, abs=0.01) and np.isnan(vm["bus_5"][1])
    assert t_k["supply_0"] == pytest.approx([360.0, 344.2], abs=0.1)
    assert "bus_5" not in t_k and "supply_0" not in vm
    assert behavior.node_state["pressure_pu"]["gas_3"][1] > 0.9


async def test_record_holds_nan_not_none():
    behavior = await _run(coupled_scenario(fail_at=1, steps=2))

    assert np.isnan(behavior.power["heat_grid"]).all()
    assert not any(v is None for series in behavior.power.values() for v in series)


def test_negative_failure_delay_is_rejected():
    with pytest.raises(ValueError, match="delay_s=-1"):
        MultiEnergyBehavior(
            create_coupled_net(), 1.0, 2, [Failure(-1, branch_ids=["line_4_5"])]
        )
