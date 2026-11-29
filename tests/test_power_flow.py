"""PowerFlowBehavior: one AC power flow per interval, curtailment, storage, failures, the MV Oberrhein scenario."""

import math
import warnings

import numpy as np
import pandapower as pp
import pandapower.control as control
import pandapower.networks as pn
import pandas as pd
import pytest
from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments.environments.power_flow import PowerFlowBehavior
from mango_energy_environments.network.oberrhein import load_oberrhein
from mango_energy_environments.network.simbench import load_simbench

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


def with_trafo(net):
    """Moves the ext_grid to a new 20 kV bus, fed through a 0.25 MVA transformer to bus 0."""
    mv = pp.create_bus(net, vn_kv=20.0)
    net.ext_grid.at[0, "bus"] = mv
    pp.create_transformer(net, mv, 0, "0.25 MVA 20/0.4 kV")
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
        k = self.port.observe("interval")
        if k is not None and (not self.seen or self.seen[-1][0] != k):
            self.seen.append((k, self.port.observe("vm_pu")))
            if k in self.plan:
                self.port.act("regulate", self.plan[k])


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
    assert behavior.loading_percent[0].max() > 100.0
    kpis = behavior.kpis()
    assert kpis["failed_power_flows"] == 1.0 and kpis["curtailed_mwh"] == 0.0
    grid = set(kpis) - {"failed_power_flows", "curtailed_mwh"}
    assert all(math.isnan(kpis[name]) for name in grid)

    converged = behavior.kpis(skip_failed=True)
    assert set(converged) == {*kpis, "converged_share"}
    no_trafo = {"max_trafo_loading_percent"}
    assert not any(math.isnan(converged[name]) for name in set(converged) - no_trafo)
    assert converged["failed_power_flows"] == 1.0
    assert converged["converged_share"] == pytest.approx(2 / 3)
    assert converged["max_loading_percent"] == pytest.approx(
        behavior.loading_percent[0].max()
    )
    assert converged["imported_mwh"] == pytest.approx(
        -behavior.net[0] - behavior.net[2]
    )
    assert converged["losses_mwh"] == pytest.approx(
        behavior.losses_mw[0] + behavior.losses_mw[2]
    )


async def test_skip_failed_without_failures_only_adds_the_converged_share():
    behavior = PowerFlowBehavior(feeder(pv_mw=0.15, load_mw=0.0), steps=2)
    await run(behavior)
    assert behavior.kpis(skip_failed=True) == {
        **behavior.kpis(),
        "converged_share": 1.0,
    }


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
    assert behavior.pp_net.res_sgen.at[0, "q_mvar"] == pytest.approx(0.01)
    assert behavior.net[0] == pytest.approx(0.03, abs=0.002)  # export minus losses
    assert behavior.cost == pytest.approx([1.0] * 3)


def test_a_load_without_active_power_keeps_its_reactive_power():
    net = feeder()
    pp.create_load(net, 1, p_mw=0.0, q_mvar=0.01)
    behavior = PowerFlowBehavior(net, steps=1)
    behavior._settle(None, 0)
    assert behavior.pp_net.load.q_mvar.iloc[-1] == 0.01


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
    assert behavior.trafo_loading_percent[18].round().tolist() == [118, 145]
    kpis = behavior.kpis()
    assert kpis["overloaded_line_intervals"] == 0.0
    assert round(kpis["max_trafo_loading_percent"]) == 145
    assert kpis["overloaded_trafo_intervals"] == 22.0
    assert behavior.observe(None, "grid_max_trafo_loading_percent") == pytest.approx(
        behavior.trafo_loading_percent[-1].max()
    )


async def test_nan_setpoints_are_rejected():
    behavior = PowerFlowBehavior(feeder(), steps=1)

    def act_nan():
        for device, action in [
            ("gen-0", "regulate"),
            ("sgen-0", "regulate"),
            ("storage-0", "regulate"),
            ("sgen-0", "set_q"),
        ]:
            with pytest.raises(ValueError):
                behavior.act(device, action, math.nan)
        for bad in (np.array(math.nan), math.inf, None, "0.01"):
            with pytest.raises(ValueError):
                behavior.act("sgen-0", "set_q", bad)

    agents = {name: Agent() for name in ("gen-0", "sgen-0", "storage-0")}
    await run(behavior, agents, act_nan)
    assert behavior.failed_intervals == []


def test_the_net_passed_in_stays_as_it_is():
    net = feeder()
    net.load["scaling"] = 0.5
    first = PowerFlowBehavior(net, steps=1)
    first.setpoints["gen-0"] = 0.05
    first._settle(None, 0)

    power, *_ = PowerFlowBehavior(net, steps=1)._settle(None, 0)
    assert power["gen-0"] == 0.0 and power["load-0"] == pytest.approx(-0.01)
    assert net.gen.at[0, "p_mw"] == 0.0 and net.load.at[0, "scaling"] == 0.5
    assert net.res_bus.empty and first.pp_net is not net


def test_limits_come_from_the_net():
    def violations(net):
        behavior = PowerFlowBehavior(net, steps=1)
        behavior._settle(None, 0)
        kpis = behavior.kpis()
        return kpis["voltage_violations"], kpis["overloaded_line_intervals"]

    net = feeder(pv_mw=0.15, load_mw=0.0)
    assert violations(net) == (2.0, 0.0)  # 1.052 and 1.105 pu; lines at 73 %
    net.bus["max_vm_pu"] = [1.2, np.nan, 1.2]
    net.line["max_loading_percent"] = [10.0, np.nan]
    assert violations(net) == (1.0, 1.0)


def test_set_q_keeps_to_the_inverter_rating():
    net = feeder(pv_mw=0.01)
    net.sgen["sn_mva"] = 0.02
    behavior = PowerFlowBehavior(net, steps=1)
    behavior._device_of["sgen-0"] = "sgen-0"
    assert behavior.observe("sgen-0", "params") == {"sn_mva": 0.02}
    behavior.act("sgen-0", "set_q", -0.05)
    behavior._settle(None, 0)
    assert behavior.pp_net.res_sgen.at[0, "q_mvar"] == pytest.approx(-0.02)
    unrated = PowerFlowBehavior(feeder(), steps=1)
    unrated._device_of["sgen-0"] = "sgen-0"
    assert unrated.observe("sgen-0", "params") == {"sn_mva": math.inf}


def test_controllers_in_the_net_take_part_in_every_power_flow():
    net = with_trafo(feeder(load_mw=0.0))
    net.ext_grid["vm_pu"] = 1.05
    control.DiscreteTapControl(net, 0, vm_lower_pu=0.99, vm_upper_pu=1.01)
    behavior = PowerFlowBehavior(net, steps=1)
    behavior._settle(None, 0)
    assert behavior.pp_net.trafo.at[0, "tap_pos"] != 0
    assert 0.99 <= behavior.vm_pu[0][0] <= 1.01


def test_reactive_load_profiles_replace_the_constant_power_factor():
    q = pd.DataFrame({0: [0.005, -0.003, 0.0]}, index=HOURS)
    behavior = PowerFlowBehavior(feeder(load_mw=0.02), {("load", "q_mvar"): q})
    for k in range(3):
        behavior._settle(None, k)
        assert behavior.pp_net.res_load.at[0, "q_mvar"] == q[0].iloc[k]
    with pytest.raises(ValueError, match="sgen"):
        PowerFlowBehavior(feeder(), {("sgen", "q_mvar"): q})


def test_a_load_scaled_to_zero_keeps_its_power_factor_under_a_profile():
    net = feeder()
    net.load["q_mvar"] = 0.01
    net.load["scaling"] = 0.0
    p = pd.DataFrame({0: [0.04]}, index=HOURS[:1])
    behavior = PowerFlowBehavior(net, {"load": p}, dt_h=1.0)
    behavior._settle(None, 0)
    assert behavior.pp_net.res_load.at[0, "p_mw"] == pytest.approx(0.04)
    assert behavior.pp_net.res_load.at[0, "q_mvar"] == pytest.approx(0.02)


def test_oberrhein_profiles_are_absolute_and_override_scaling():
    reference = pn.mv_oberrhein()
    behavior = PowerFlowBehavior(*load_oberrhein(load_scale=1.0, pv_scale=1.0))
    behavior._settle(None, 18)
    np.testing.assert_allclose(
        behavior.pp_net.res_load.p_mw, reference.load.p_mw * reference.load.scaling
    )
    behavior._settle(None, 12)
    np.testing.assert_allclose(behavior.pp_net.res_sgen.p_mw, reference.sgen.sn_mva)
    assert (behavior.pp_net.sgen.scaling == 1.0).all()


def test_time_index_labels_the_record():
    load = pd.DataFrame({0: [0.01, 0.02, 0.01]}, index=HOURS)
    behavior = PowerFlowBehavior(feeder(), {"load": load}, steps=2)
    for k in range(2):
        behavior._settle(None, k)
    pd.testing.assert_index_equal(behavior.time_index, HOURS[:2])
    pd.testing.assert_index_equal(pd.DataFrame(behavior.vm_pu).index, HOURS[:2])
    pd.testing.assert_index_equal(
        PowerFlowBehavior(feeder(), steps=2).time_index, pd.RangeIndex(2)
    )


def test_load_simbench_keeps_the_reactive_load_profiles():
    with warnings.catch_warnings():
        warnings.simplefilter("error", FutureWarning)
        net, profiles = load_simbench("1-LV-rural1--0-sw")
    q = profiles[("load", "q_mvar")]
    assert q.shape == profiles["load"].shape and q.abs().sum().sum() > 0
    behavior = PowerFlowBehavior(net, profiles, steps=1)
    behavior._settle(None, 0)
    pd.testing.assert_series_equal(
        behavior.pp_net.load.q_mvar, q.iloc[0], check_names=False
    )


def test_a_net_without_slack_or_with_unconnected_devices_fails_at_once():
    net = feeder()
    net.ext_grid.drop(0, inplace=True)
    with pytest.raises(ValueError, match="ext_grid"):
        PowerFlowBehavior(net, steps=1)
    net = feeder()
    pp.create_load(net, pp.create_bus(net, vn_kv=0.4), 0.01)
    with pytest.raises(ValueError, match="load-1"):
        PowerFlowBehavior(net, steps=1)
    net = feeder()
    net.bus.at[2, "in_service"] = False
    with pytest.raises(ValueError, match=r"\['sgen-0', 'storage-0'\]"):
        PowerFlowBehavior(net, steps=1)
