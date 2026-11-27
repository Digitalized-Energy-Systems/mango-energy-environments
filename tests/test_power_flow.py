"""PowerFlowBehavior: one AC power flow per interval, curtailment, storage, failures, the MV Oberrhein scenario."""

import math

import pandapower as pp
import pandas as pd
import pytest
from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments.environments.power_flow import PowerFlowBehavior
from mango_energy_environments.network.oberrhein import load_oberrhein

HOURS = pd.date_range("2024-01-01", periods=3, freq="h")


def feeder(pv_mw=0.0, load_mw=0.02):
    """0.4 kV: bus 0 (ext_grid) - 300 m - bus 1 (gen, load) - 300 m - bus 2 (PV, storage)."""
    net = pp.create_empty_network()
    b0, b1, b2 = (pp.create_bus(net, vn_kv=0.4) for _ in range(3))
    pp.create_ext_grid(net, b0)
    for a, b in ((b0, b1), (b1, b2)):
        pp.create_line(net, a, b, 0.3, "NAYY 4x150 SE")
    gen = pp.create_gen(
        net, b1, 0.0, min_p_mw=0.0, max_p_mw=0.1, min_q_mvar=0.0, max_q_mvar=0.0
    )
    pp.create_poly_cost(net, gen, "gen", cp1_eur_per_mw=20.0)
    pp.create_load(net, b1, load_mw)
    pp.create_sgen(net, b2, pv_mw)
    pp.create_storage(
        net, b2, 0.0, max_e_mwh=0.1, soc_percent=50.0, min_p_mw=-0.08, max_p_mw=0.08
    )
    return net


def contract_behavior(request):
    return PowerFlowBehavior(feeder(), steps=3)


class Sensing(Agent):
    """Senses its voltage at the start of each interval, acts per plan."""

    def __init__(self, plan=None):
        super().__init__()
        self.plan = plan or {}
        self.seen = []

    def on_step(self, env, clock, step_size_s):
        k = self.environment.interval_at(clock.time)
        if k is not None and (not self.seen or self.seen[-1][0] != k):
            self.seen.append((k, self.environment.observe(self.aid, "vm_pu")))
            if k in self.plan:
                self.environment.act(self.aid, "regulate", self.plan[k])


async def run(behavior, agents=None, before=lambda: None):
    world = create_world(environment=DefaultEnvironment(behavior=behavior))
    for name, agent in (agents or {}).items():
        world.register(agent, suggested_aid=name, device=name)
    async with world:
        before()
        await world.step_until(behavior.steps * behavior.dt_s)


async def test_curtailment_lowers_the_voltage():
    behavior = PowerFlowBehavior(feeder(pv_mw=0.15, load_mw=0.0), steps=2)
    pv = Sensing({1: 0.05})
    await run(behavior, {"sgen-0": pv})

    assert behavior.power["sgen-0"] == [0.15, 0.05]
    (k0, before), (k1, too_high) = pv.seen
    assert before is None and too_high > 1.05
    assert behavior.vm_pu[1][2] < too_high
    kpis = behavior.kpis()
    assert kpis["curtailed_mwh"] == pytest.approx(0.1)
    assert kpis["max_vm_pu"] == pytest.approx(too_high)
    assert kpis["voltage_violations"] >= 1


async def test_overload_and_a_failed_power_flow_are_counted_and_the_run_goes_on():
    load = pd.DataFrame({0: [0.25, 5.0, 0.02]}, index=HOURS)
    behavior = PowerFlowBehavior(feeder(), {"load": load})
    await run(behavior)

    assert behavior.steps == 3 and behavior.dt_h == 1.0
    assert behavior.failed_intervals == [1] and math.isnan(behavior.net[1])
    assert behavior.vm_pu[1].isna().all() and not behavior.vm_pu[2].isna().any()
    kpis = behavior.kpis()
    assert kpis["failed_power_flows"] == 1.0
    assert kpis["overloaded_line_intervals"] == 1.0
    assert kpis["max_loading_percent"] > 100.0


async def test_storage_keeps_to_its_power_limit_and_state_of_charge():
    behavior = PowerFlowBehavior(feeder(), steps=4, dt_h=0.25)
    await run(
        behavior,
        {"storage-0": Agent()},
        lambda: behavior.act("storage-0", "schedule", [1.0, 1.0, 1.0, -1.0]),
    )

    assert behavior.power["storage-0"] == pytest.approx([0.08, 0.08, 0.04, -0.08])
    assert behavior.observe("storage-0", "state") == {"soc": pytest.approx(0.02)}
    assert behavior.pp_net.storage.at[0, "p_mw"] == pytest.approx(0.08)  # charging


async def test_defaults_observations_and_reactive_power():
    net = feeder(load_mw=0.02)
    net.gen.at[0, "p_mw"] = 0.05
    pv = pd.DataFrame({0: [0.0, 0.03, 0.01]}, index=HOURS)
    behavior = PowerFlowBehavior(net, {"sgen": pv})

    def observe_and_act():
        assert behavior.observe("sgen-0", "available_mw") == [0.0, 0.03, 0.01]
        assert behavior.observe("sgen-0", "residual") == pytest.approx(
            [0.02, -0.01, 0.01]
        )
        assert behavior.observe("gen-0", "params") == {
            "p_min": 0.0,
            "p_max": 0.1,
            "a": 0.0,
            "b": 20.0,
        }
        behavior.act("sgen-0", "set_q", 0.01)

    await run(behavior, {"sgen-0": Agent(), "gen-0": Agent()}, observe_and_act)

    assert behavior.power["gen-0"] == [0.05] * 3
    assert behavior.power["sgen-0"] == [0.0, 0.03, 0.01]
    assert net.res_sgen.at[0, "q_mvar"] == pytest.approx(0.01)
    assert behavior.net[0] == pytest.approx(0.03, abs=0.002)  # export minus losses
    assert behavior.cost == pytest.approx([1.0] * 3)


def test_a_load_without_active_power_keeps_its_reactive_power():
    net = feeder()
    pp.create_load(net, 1, p_mw=0.0, q_mvar=0.01)
    behavior = PowerFlowBehavior(net, steps=1)
    behavior._settle(None, 0)
    assert net.load.q_mvar.iloc[-1] == 0.01


def test_profiles_without_time_index_need_dt_h():
    with pytest.raises(ValueError, match="dt_h"):
        PowerFlowBehavior(feeder(), {"load": pd.DataFrame({0: [0.1, 0.2]})})
    given = PowerFlowBehavior(feeder(), {"load": pd.DataFrame({0: [0.1]})}, dt_h=0.5)
    assert given.steps == 1 and given.dt_h == 0.5


async def test_oberrhein_peak_hour_loads_lines_to_97_percent():
    behavior = PowerFlowBehavior(*load_oberrhein())
    await run(behavior)

    peak = behavior.loading_percent[18]
    assert round(peak.max()) == 97 and round(behavior.vm_pu[18].min(), 2) == 0.92
    assert behavior.kpis()["overloaded_line_intervals"] == 0.0
