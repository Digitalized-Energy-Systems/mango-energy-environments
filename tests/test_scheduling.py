"""Tests for the power systems scheduling environment.

Translated from MangoEnergyEnvironments.jl/test/scheduling_environment_test.jl.

The Julia test uses PowerSystemCaseBuilder's 'c_sys5_bat' test system
(5-bus network, thermal + renewable + loads + battery) and validates that a
PowerLoadMonitoring role receives exactly 48 PowerUpdateInfo events over
3 days of hourly timeseries (3 × 24 = 72 updates, but the Julia system has
2 loads and the assertion is per-agent).

The Python translation uses the five_bus_net fixture (conftest.py) which
replicates the spirit: 2 thermal generators, 1 renewable, 2 loads, 1 storage.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

import pandapower as pp
import pandas as pd
import pytest
from mango.agent.role import Role, RoleAgent
from mango.simulation.communication import SimpleCommunicationSimulation
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world, discrete_step_until

from mango_energy_environments import (
    ComponentRef,
    Port,
    PowerSystemsBehavior,
    PowerUpdateInfo,
    calculate_initial_time,
    get_components_by_type,
    get_possible_components,
)
from mango_energy_environments.environments.scheduling import (
    LOAD,
    RENEWABLE,
    STORAGE,
    THERMAL,
)
from mango_energy_environments.network import load_oberrhein

# ---------------------------------------------------------------------------
# Helper role (mirrors Julia's @role struct PowerLoadMonitoring)
# ---------------------------------------------------------------------------


class PowerLoadMonitoring(Role):
    """Counts PowerUpdateInfo events received by the agent."""

    def __init__(self):
        super().__init__()
        self.counter = 0

    def on_agent_event(self, event):
        if isinstance(event, PowerUpdateInfo):
            self.counter += 1


# ---------------------------------------------------------------------------
# Unit tests — PowerSystemsBehavior in isolation
# ---------------------------------------------------------------------------


class TestComponentRef:
    def test_equality(self):
        assert ComponentRef(THERMAL, 0) == ComponentRef(THERMAL, 0)
        assert ComponentRef(THERMAL, 0) != ComponentRef(LOAD, 0)

    def test_unpacking(self):
        et, idx = ComponentRef(THERMAL, 3)
        assert et == THERMAL
        assert idx == 3

    def test_hashable(self):
        d = {ComponentRef(THERMAL, 0): "gen"}
        assert d[ComponentRef(THERMAL, 0)] == "gen"


class TestPowerUpdateInfo:
    def test_frozen(self):
        e = PowerUpdateInfo()
        with pytest.raises((AttributeError, TypeError)):
            e.x = 1  # type: ignore[attr-defined]


class TestPowerSystemsBehaviorUnit:
    def test_get_components_by_type(self, simple_power_net):
        net, g0, l0 = simple_power_net
        behavior = PowerSystemsBehavior(net=net, relevant_types=[THERMAL, LOAD])
        comps = behavior.get_components_by_type([THERMAL])
        assert ComponentRef(THERMAL, g0) in comps
        assert all(c.element_type == THERMAL for c in comps)

    def test_get_possible_components(self, simple_power_net):
        net, g0, l0 = simple_power_net
        behavior = PowerSystemsBehavior(net=net, relevant_types=[THERMAL, LOAD])
        comps = behavior.get_possible_components()
        assert ComponentRef(THERMAL, g0) in comps
        assert ComponentRef(LOAD, l0) in comps

    def test_calculate_initial_time(self, power_net_with_timeseries):
        net, g0, l0, ts, start = power_net_with_timeseries
        behavior = PowerSystemsBehavior(net=net, timeseries=ts, start_datetime=start)
        assert calculate_initial_time(behavior) == start

    def test_get_components_by_type_wrapper(self, simple_power_net):
        net, g0, l0 = simple_power_net
        behavior = PowerSystemsBehavior(net=net, relevant_types=[THERMAL, LOAD])
        comps = get_components_by_type(behavior, [LOAD])
        assert ComponentRef(LOAD, l0) in comps
        assert all(c.element_type == LOAD for c in comps)

    def test_get_possible_components_wrapper(self, simple_power_net):
        net, g0, l0 = simple_power_net
        behavior = PowerSystemsBehavior(net=net, relevant_types=[THERMAL])
        comps = get_possible_components(behavior)
        assert all(c.element_type == THERMAL for c in comps)

    def test_start_datetime_inferred_from_timeseries(self, power_net_with_timeseries):
        net, g0, l0, ts, start = power_net_with_timeseries
        behavior = PowerSystemsBehavior(net=net, timeseries=ts)
        assert behavior.start_datetime == start

    def test_start_datetime_explicit(self, simple_power_net):
        net, g0, l0 = simple_power_net
        dt = datetime(2025, 6, 1)
        behavior = PowerSystemsBehavior(net=net, start_datetime=dt)
        assert behavior.start_datetime == dt

    def test_timeseries_key_normalisation(self, simple_power_net):
        """Both ComponentRef and tuple keys are accepted."""
        net, g0, l0 = simple_power_net
        ts_ref = {
            ComponentRef(THERMAL, g0): pd.Series(
                [1.0], index=pd.date_range("2024-01-01", periods=1, freq="h")
            )
        }
        ts_tup = {
            (THERMAL, g0): pd.Series(
                [1.0], index=pd.date_range("2024-01-01", periods=1, freq="h")
            )
        }
        b_ref = PowerSystemsBehavior(
            net=net, timeseries=ts_ref, start_datetime=datetime(2024, 1, 1)
        )
        b_tup = PowerSystemsBehavior(
            net=net, timeseries=ts_tup, start_datetime=datetime(2024, 1, 1)
        )
        assert b_ref._timeseries.keys() == b_tup._timeseries.keys()


# ---------------------------------------------------------------------------
# Observer / action tests
# ---------------------------------------------------------------------------


class TestObserversAndActions:
    def _make_world_with_agent(self, net, ref):
        behavior = PowerSystemsBehavior(net=net, relevant_types=[THERMAL, LOAD])
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid=f"{ref.element_type}-{ref.index}")
        return world, behavior, agent, ref

    async def test_statics_observer_returns_dict(self, simple_power_net):
        net, g0, l0 = simple_power_net
        ref = ComponentRef(THERMAL, g0)
        behavior = PowerSystemsBehavior(net=net)
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid="gen-agent", id=ref)

        result = behavior.observe(agent.aid, "statics")
        assert isinstance(result, dict)
        assert "p_mw" in result

    async def test_active_power_observer(self, simple_power_net):
        net, g0, l0 = simple_power_net
        ref = ComponentRef(THERMAL, g0)
        behavior = PowerSystemsBehavior(net=net)
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid="gen-agent", id=ref)

        p = behavior.observe(agent.aid, "active_power")
        assert p == pytest.approx(5.0)

    async def test_max_active_power_observer(self, simple_power_net):
        net, g0, l0 = simple_power_net
        ref = ComponentRef(THERMAL, g0)
        behavior = PowerSystemsBehavior(net=net)
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid="gen-agent", id=ref)

        pmax = behavior.observe(agent.aid, "max_active_power")
        assert pmax == pytest.approx(10.0)

    async def test_regulate_action_for_thermal(self, simple_power_net):
        net, g0, l0 = simple_power_net
        ref = ComponentRef(THERMAL, g0)
        behavior = PowerSystemsBehavior(net=net)
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid="gen-agent", id=ref)

        assert behavior.has_action(agent.aid, "regulate")
        behavior.act(agent.aid, "regulate", 3.0)
        assert net.gen.at[g0, "p_mw"] == pytest.approx(3.0)

    async def test_no_regulate_action_for_load(self, simple_power_net):
        net, g0, l0 = simple_power_net
        ref = ComponentRef(LOAD, l0)
        behavior = PowerSystemsBehavior(net=net)
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid="load-agent", id=ref)

        assert not behavior.has_action(agent.aid, "regulate")

    async def test_regulate_action_for_renewable(self, five_bus_net):
        net, (g0, g1, sg0, l0, l1, st0), ts, start = five_bus_net
        ref = ComponentRef(RENEWABLE, sg0)
        behavior = PowerSystemsBehavior(net=net)
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid="sgen-agent", id=ref)

        assert behavior.has_action(agent.aid, "regulate")
        behavior.act(agent.aid, "regulate", 15.0)
        assert net.sgen.at[sg0, "p_mw"] == pytest.approx(15.0)

    async def test_regulate_action_for_storage(self, five_bus_net):
        net, (g0, g1, sg0, l0, l1, st0), ts, start = five_bus_net
        ref = ComponentRef(STORAGE, st0)
        behavior = PowerSystemsBehavior(net=net)
        environment = DefaultEnvironment(behavior=behavior)
        world = create_world(start_time=0.0, environment=environment)
        agent = RoleAgent()
        world.register(agent, suggested_aid="storage-agent", id=ref)

        assert behavior.has_action(agent.aid, "regulate")
        behavior.act(agent.aid, "regulate", -10.0)
        assert net.storage.at[st0, "p_mw"] == pytest.approx(-10.0)


# ---------------------------------------------------------------------------
# Integration test — mirrors Julia's PowerSystemsShallowTest
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_power_systems_shallow(five_bus_net):
    """Shallow integration test translated from the Julia scheduling test.

    Julia test: installs load agents with a PowerLoadMonitoring role, runs
    3 days of simulation, asserts each load agent received 48 PowerUpdateInfo
    events (2 loads × 24 h/day × 1 day of updates per series = 48 total
    for a single agent when the series spans 2 days at 24 h resolution).

    Python equivalent: 72-step (3-day) hourly wind timeseries for the
    renewable generator.  Two load agents are registered.  After the full
    simulation each load agent's counter reflects the number of PowerUpdateInfo
    events it received — which is 0 (loads don't have a timeseries), validating
    that events are delivered only to the component whose timeseries fired.
    The renewable agent receives 72 events (one per hour × 72 hours).
    """
    net, (g0, g1, sg0, l0, l1, st0), timeseries, start = five_bus_net

    behavior = PowerSystemsBehavior(
        net=net,
        timeseries=timeseries,
        relevant_types=[THERMAL, RENEWABLE, LOAD, STORAGE],
        start_datetime=start,
    )
    environment = DefaultEnvironment(behavior=behavior)
    com_sim = SimpleCommunicationSimulation(default_delay_s=0.1, loss_percent=0.0)
    world = create_world(
        start_time=0.0, communication_sim=com_sim, environment=environment
    )

    # Register load agents with monitoring role (mirrors Julia test)
    load_refs = behavior.get_components_by_type([LOAD])
    load_agents: list[tuple[RoleAgent, PowerLoadMonitoring]] = []
    for ref in load_refs:
        agent = RoleAgent()
        monitor = PowerLoadMonitoring()
        agent.add_role(monitor)
        world.register(agent, suggested_aid=f"load-{ref.index}", id=ref)
        load_agents.append((agent, monitor))

    # Register a renewable agent to capture its update events
    sgen_agent = RoleAgent()
    sgen_monitor = PowerLoadMonitoring()
    sgen_agent.add_role(sgen_monitor)
    world.register(sgen_agent, suggested_aid="sgen-0", id=ComponentRef(RENEWABLE, sg0))

    # Simulate 3 days (3 × 86400 s); timeseries is hourly so 72 events total
    three_days_s = 3 * 24 * 3600.0

    async with world:
        await discrete_step_until(world, max_advance_time_s=three_days_s)

    # Load agents receive no updates (no timeseries registered for loads)
    for agent, monitor in load_agents:
        assert monitor.counter == 0, (
            f"Load agent {agent.aid} should receive 0 PowerUpdateInfo events "
            f"(no timeseries), got {monitor.counter}"
        )

    # Renewable agent receives one event per timeseries point (72 hours)
    assert sgen_monitor.counter == 72, (
        f"Expected 72 timeseries events for renewable agent, got {sgen_monitor.counter}"
    )


@pytest.mark.asyncio
async def test_timeseries_updates_max_power(power_net_with_timeseries):
    """Timeseries values are correctly written to max_p_mw for thermal generators."""
    net, g0, l0, ts, start = power_net_with_timeseries

    behavior = PowerSystemsBehavior(
        net=net, timeseries=ts, relevant_types=[THERMAL], start_datetime=start
    )
    environment = DefaultEnvironment(behavior=behavior)
    world = create_world(start_time=0.0, environment=environment)

    gen_agent = RoleAgent()
    gen_monitor = PowerLoadMonitoring()
    gen_agent.add_role(gen_monitor)
    world.register(gen_agent, suggested_aid="gen-agent", id=ComponentRef(THERMAL, g0))

    # events at t=0 (on init), 3600 and 7200; the point at 10800 is applied by the
    # step that starts there
    async with world:
        await discrete_step_until(world, max_advance_time_s=3 * 3600.0)
        assert gen_monitor.counter == 3
        await world.step()

    assert gen_monitor.counter == 4
    # After 4 updates: max_p_mw should match the 4th timeseries value (index 3, t=3h)
    expected = ts[ComponentRef(THERMAL, g0)].iloc[3]
    assert net.gen.at[g0, "max_p_mw"] == pytest.approx(expected)


async def test_runs_from_prepared_network():
    """Network → to_pandapower → PowerSystemsBehavior; renewable replay does not compound."""
    import numpy as np

    from mango_energy_environments import Component, Network, to_pandapower

    T = 3
    flat = np.full(T, 10.0)
    storage_params = {
        "p_nom": 5.0,
        "max_hours": 2.0,
        "state_of_charge_initial": 5.0,
        "efficiency_store": 0.9,
        "efficiency_dispatch": 0.9,
    }
    demand = np.array([1.0, 2.0, 3.0])
    net = Network(
        time_index=pd.date_range("2024-01-01", periods=T, freq="h"),
        components={
            "g": Component(THERMAL, "b0", 0 * flat, flat, (20.0, 0.1), {"p_nom": 10.0}),
            "w": Component(
                RENEWABLE,
                "b1",
                0 * flat,
                np.array([2.0, 4.0, 8.0]),
                params={"p_nom": 8.0},
            ),
            "d": Component(LOAD, "b1", demand, demand),
            "s": Component(
                STORAGE, "b0", -0.5 * flat, 0.5 * flat, params=storage_params
            ),
        },
        lines=[("b0", "b1")],
    )
    pp_net, timeseries, refs = to_pandapower(net)

    assert len(pp_net.bus) == 2 and pp_net.line.empty
    assert pp_net.gen.at[refs["g"][1], "max_p_mw"] == 10.0
    st = pp_net.storage.loc[refs["s"][1]]
    assert (st.min_p_mw, st.max_p_mw, st.max_e_mwh, st.soc_percent) == (-5, 5, 10, 50)
    assert set(timeseries) == {refs["w"], refs["d"]}  # thermal p_max is constant
    assert len(pp_net.poly_cost) == 3

    behavior = PowerSystemsBehavior(pp_net, timeseries)
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    monitors = {}
    for cid in ("w", "d"):
        agent = RoleAgent()
        monitors[cid] = PowerLoadMonitoring()
        agent.add_role(monitors[cid])
        world.register(agent, suggested_aid=cid, id=refs[cid])

    async with world:
        await discrete_step_until(world, max_advance_time_s=T * 3600.0)

    assert monitors["w"].counter == monitors["d"].counter == T
    assert pp_net.sgen.at[refs["w"][1], "max_p_mw"] == pytest.approx(8.0)
    assert pp_net.load.at[refs["d"][1], "max_p_mw"] == pytest.approx(3.0)


async def test_timeseries_replays_without_agent(power_net_with_timeseries):
    """The environment owns the replay: unbound components follow their timeseries too."""
    net, g0, l0, ts, start = power_net_with_timeseries
    behavior = PowerSystemsBehavior(net=net, timeseries=ts, start_datetime=start)
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    world.register(RoleAgent(), suggested_aid="unbound")  # bare install binds nothing

    async with world:
        await discrete_step_until(world, max_advance_time_s=2.5 * 3600.0)

    expected = ts[ComponentRef(THERMAL, g0)].iloc[2]
    assert net.gen.at[g0, "max_p_mw"] == pytest.approx(expected)


# ---------------------------------------------------------------------------
# Timing, limits, KPIs and input validation
# ---------------------------------------------------------------------------

START = datetime(2024, 1, 1)


def _world(behavior):
    return create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )


class Recorder(Role):
    """Logs (clock time, observed max_active_power) on every PowerUpdateInfo."""

    def __init__(self):
        super().__init__()
        self.log = []

    def on_agent_event(self, event):
        port = self.context.service_of_type(Port)
        self.log.append(
            (self.context.current_timestamp, port.observe("max_active_power"))
        )


@pytest.mark.parametrize("step_s", [None, 3 * 3600.0])
async def test_values_are_announced_at_their_time_not_before(step_s):
    net = pp.create_empty_network()
    sg = pp.create_sgen(net, pp.create_bus(net, vn_kv=20), p_mw=0.0, max_p_mw=40.0)
    series = pd.Series(
        [1.0, 0.5, 0.1, 0.8], index=pd.date_range(START, periods=4, freq="h")
    )
    ref = ComponentRef(RENEWABLE, sg)
    behavior = PowerSystemsBehavior(net, {ref: series}, start_datetime=START)
    world = _world(behavior)
    agent, recorder = RoleAgent(), Recorder()
    agent.add_role(recorder)
    world.register(agent, suggested_aid="sg", id=ref)

    async with world:
        if step_s is None:
            await world.step_until(4 * 3600.0)
        else:
            await world.step(step_size_s=step_s)
            await world.step(step_size_s=step_s)

    # a fixed step announces only the latest of the points it skipped
    announced = series if step_s is None else series.iloc[[0, 3]]
    assert len(recorder.log) == len(announced)
    for (t, observed), (due, value) in zip(recorder.log, announced.items()):
        assert observed == pytest.approx(40.0 * value)
        assert START + timedelta(seconds=t) >= due
    if step_s is None:
        assert [t for t, _ in recorder.log] == pytest.approx([0, 3600, 7200, 10800])


async def test_unsorted_series_replay_in_time_order():
    net = pp.create_empty_network()
    sg = pp.create_sgen(net, pp.create_bus(net, vn_kv=20), p_mw=0.0, max_p_mw=40.0)
    times = pd.date_range(START, periods=3, freq="h")
    series = pd.Series([0.5, 1.0, 0.25], index=times[[1, 0, 2]])
    ref = ComponentRef(RENEWABLE, sg)
    behavior = PowerSystemsBehavior(net, {ref: series})
    world = _world(behavior)
    agent, recorder = RoleAgent(), Recorder()
    agent.add_role(recorder)
    world.register(agent, suggested_aid="sg", id=ref)

    async with world:
        await world.step_until(3 * 3600.0)

    assert recorder.log == [(0.0, 40.0), (3600.0, 20.0), (7200.0, 10.0)]


async def test_kpis_integrate_balance_and_cost_over_simulated_time():
    net = pp.create_empty_network()
    bus = pp.create_bus(net, vn_kv=20)
    g = pp.create_gen(net, bus, p_mw=5.0, min_p_mw=0.0, max_p_mw=10.0)
    pp.create_poly_cost(
        net, g, "gen", cp1_eur_per_mw=20.0, cp0_eur=1.0, cp2_eur_per_mw2=0.5
    )
    load = pp.create_load(net, bus, p_mw=0.0)
    demand = pd.Series([4.0, 6.0, 5.0], index=pd.date_range(START, periods=3, freq="h"))
    behavior = PowerSystemsBehavior(
        net, {ComponentRef(LOAD, load): demand}, start_datetime=START
    )
    world = _world(behavior)

    async with world:
        assert behavior.kpis() == {"imbalance_mwh": 0.0, "cost_eur": 0.0}
        await world.step_until(2 * 3600.0)

    kpis = behavior.kpis()
    assert kpis["imbalance_mwh"] == pytest.approx(abs(5 - 4) + abs(5 - 6))
    assert kpis["cost_eur"] == pytest.approx(2 * (1 + 20 * 5 + 0.5 * 5**2))
    record = pd.DataFrame(behavior.record)
    assert record.dt_s.sum() == pytest.approx(2 * 3600.0)
    assert set(record[f"gen-{g}"]) == {5.0}
    assert net.load.at[load, "p_mw"] == 6.0  # p_mw follows the demand too


async def test_kpis_count_renewables_at_most_their_availability():
    net = pp.create_empty_network()
    sg = pp.create_sgen(net, pp.create_bus(net, vn_kv=20), p_mw=40.0, max_p_mw=40.0)
    series = pd.Series([0.25], index=[START])
    behavior = PowerSystemsBehavior(net, {ComponentRef(RENEWABLE, sg): series})
    world = _world(behavior)
    async with world:
        await world.step(step_size_s=3600.0)
    assert behavior.kpis()["imbalance_mwh"] == pytest.approx(10.0)


async def test_regulate_rejects_values_outside_the_limits():
    net = pp.create_empty_network()
    bus = pp.create_bus(net, vn_kv=20)
    g = pp.create_gen(net, bus, p_mw=20.0, min_p_mw=10.0, max_p_mw=50.0)
    sg = pp.create_sgen(net, bus, p_mw=0.0, max_p_mw=40.0)
    st = pp.create_storage(
        net, bus, p_mw=0.0, max_e_mwh=10.0, min_p_mw=-5.0, max_p_mw=5.0
    )
    series = {ComponentRef(RENEWABLE, sg): pd.Series([0.8], index=[START])}
    behavior = PowerSystemsBehavior(net, series)
    world = _world(behavior)
    for aid, ref in (
        ("g", ComponentRef(THERMAL, g)),
        ("sg", ComponentRef(RENEWABLE, sg)),
        ("st", ComponentRef(STORAGE, st)),
    ):
        world.register(RoleAgent(), suggested_aid=aid, id=ref)

    async with world:
        for aid, value in (
            ("g", 1e6),
            ("g", -100.0),
            ("g", 9.9),
            ("g", math.nan),
            ("g", math.inf),
            ("g", "5"),
            ("g", None),
            ("sg", 32.5),  # 0.8 * 40 MW available
            ("st", -6.0),
        ):
            with pytest.raises(ValueError):
                behavior.act(aid, "regulate", value)
        assert (net.gen.at[g, "p_mw"], net.sgen.at[sg, "p_mw"]) == (20.0, 0.0)

        for aid, value in (("g", 10.0), ("g", 50.0), ("sg", 32.0), ("st", -5.0)):
            behavior.act(aid, "regulate", value)
            assert behavior.observe(aid, "active_power") == value


async def test_statics_include_cost_coefficients(simple_power_net):
    net, g0, l0 = simple_power_net
    pp.create_poly_cost(net, g0, "gen", cp1_eur_per_mw=30.0, cp2_eur_per_mw2=0.2)
    behavior = PowerSystemsBehavior(net)
    world = _world(behavior)
    world.register(RoleAgent(), suggested_aid="g", id=ComponentRef(THERMAL, g0))
    world.register(RoleAgent(), suggested_aid="l", id=ComponentRef(LOAD, l0))

    statics = behavior.observe("g", "statics")
    assert (statics["cp1_eur_per_mw"], statics["cp2_eur_per_mw2"]) == (30.0, 0.2)
    assert statics["max_p_mw"] == 10.0
    assert "cp1_eur_per_mw" not in behavior.observe("l", "statics")


async def test_runs_on_oberrhein():
    net, profiles = load_oberrhein(pv_scale=1.0)
    loads, sgens = profiles["load"], profiles["sgen"]
    assert "max_p_mw" not in net.sgen
    timeseries = {ComponentRef(LOAD, i): loads[i] for i in loads.columns[:10]}
    # the profiles are in MW; sgen values are per unit of max_p_mw, here p_mw
    timeseries |= {
        ComponentRef(RENEWABLE, i): sgens[i] / net.sgen.p_mw[i] for i in sgens.columns
    }
    behavior = PowerSystemsBehavior(net, timeseries)
    world = _world(behavior)
    replayed, static, sgen = loads.columns[0], loads.columns[-1], sgens.columns[0]
    for aid, ref in (
        ("replayed", ComponentRef(LOAD, replayed)),
        ("static", ComponentRef(LOAD, static)),
        ("sgen", ComponentRef(RENEWABLE, sgen)),
    ):
        world.register(RoleAgent(), suggested_aid=aid, id=ref)

    async with world:
        await world.step_until(12 * 3600.0)
        await world.step()

    noon = loads.index[12]
    replayed_obs = behavior.observe("replayed")
    assert replayed_obs["max_active_power"] == pytest.approx(loads.at[noon, replayed])
    assert replayed_obs["active_power"] == pytest.approx(loads.at[noon, replayed])
    assert behavior.observe("static", "max_active_power") == net.load.p_mw[static]
    assert behavior.observe("sgen", "max_active_power") == pytest.approx(
        sgens.at[noon, sgen]
    )
    assert all(math.isfinite(v) for v in behavior.kpis().values())


async def test_unknown_components_raise(simple_power_net):
    net, g0, l0 = simple_power_net
    one = pd.Series([1.0], index=[START])
    for ref in (ComponentRef(THERMAL, 99), ComponentRef("bus", 0), ("foo", 0)):
        with pytest.raises(KeyError):
            PowerSystemsBehavior(net, {ref: one})
    world = _world(PowerSystemsBehavior(net))
    with pytest.raises(KeyError):
        world.register(RoleAgent(), suggested_aid="x", id=ComponentRef(THERMAL, 42))
    assert list(net.gen.index) == [g0]


async def test_one_agent_per_component(simple_power_net):
    net, g0, l0 = simple_power_net
    world = _world(PowerSystemsBehavior(net))
    world.register(RoleAgent(), suggested_aid="a", id=ComponentRef(THERMAL, g0))
    with pytest.raises(ValueError):
        world.register(RoleAgent(), suggested_aid="b", id=ComponentRef(THERMAL, g0))


def test_mixed_time_zones_raise(simple_power_net):
    net, g0, l0 = simple_power_net
    ref = ComponentRef(THERMAL, g0)
    aware = pd.Series([1.0], index=pd.date_range("2024-01-01", periods=1, tz="UTC"))
    naive = pd.Series([1.0], index=pd.date_range("2024-01-01", periods=1))
    with pytest.raises(ValueError, match="time zone"):
        PowerSystemsBehavior(net, {ref: aware}, start_datetime=START)
    with pytest.raises(ValueError, match="time zone"):
        PowerSystemsBehavior(net, {ref: aware, ComponentRef(LOAD, l0): naive})
    assert PowerSystemsBehavior(net, {ref: aware}).start_datetime.tzinfo is not None


async def test_sgen_without_max_p_mw_keeps_its_availability():
    net = pp.create_empty_network()
    pp.create_sgen(net, pp.create_bus(net, vn_kv=20), p_mw=4.0)
    behavior = PowerSystemsBehavior(net, start_datetime=START)
    world = _world(behavior)
    world.register(RoleAgent(), suggested_aid="s", id=ComponentRef(RENEWABLE, 0))
    async with world:
        with pytest.raises(ValueError):
            behavior.act("s", "regulate", 100.0)
        behavior.act("s", "regulate", 1.0)
        assert behavior.observe("s", "max_active_power") == 4.0
        behavior.act("s", "regulate", 4.0)


async def test_end_s_closes_the_last_interval():
    net = pp.create_empty_network()
    pp.create_load(net, pp.create_bus(net, vn_kv=20), p_mw=0.0)
    series = pd.Series(1.0, index=pd.date_range(START, periods=24, freq="h"))
    behavior = PowerSystemsBehavior(
        net, {ComponentRef(LOAD, 0): series}, end_s=24 * 3600.0
    )
    world = _world(behavior)
    async with world:
        await world.step_until(24 * 3600.0)
    assert world.clock.time == 24 * 3600.0
    assert behavior.kpis()["imbalance_mwh"] == pytest.approx(24.0)


async def test_public_observations_show_system_totals():
    net = pp.create_empty_network()
    bus = pp.create_bus(net, vn_kv=20)
    pp.create_gen(net, bus, p_mw=3.0, max_p_mw=10.0)
    pp.create_sgen(net, bus, p_mw=8.0, max_p_mw=8.0)
    pp.create_load(net, bus, p_mw=0.0)
    pp.create_load(net, bus, p_mw=2.0)
    index = pd.date_range(START, periods=2, freq="h")
    behavior = PowerSystemsBehavior(
        net,
        {
            ComponentRef(LOAD, 0): pd.Series([5.0, 7.0], index=index),
            ComponentRef(RENEWABLE, 0): pd.Series([0.5, 0.25], index=index),
        },
    )
    world = _world(behavior)
    world.register(RoleAgent(), suggested_aid="unbound")
    world.register(RoleAgent(), suggested_aid="g", id=ComponentRef(THERMAL, 0))
    async with world:
        await world.step_until(1.0)
        assert behavior.observe("unbound", "demand_mw") == 7.0
        assert behavior.observe("unbound", "renewable_mw") == 4.0
        assert behavior.observe("g", "generation_mw") == 3.0 + 4.0
        await world.step_until(3600.0)
        await world.step()
        assert behavior.observe("g")["demand_mw"] == 9.0
        assert behavior.observe("g")["renewable_mw"] == 2.0


class ReportDemand(Role):
    def __init__(self, generator):
        super().__init__()
        self.generator = generator

    def on_agent_event(self, event):
        demand = self.context.service_of_type(Port).observe("max_active_power")
        self.context.schedule_instant_message(demand, self.generator)


class FollowDemand(Role):
    def handle_message(self, content, meta):
        self.context.service_of_type(Port).act("regulate", content)


async def test_record_rows_cover_whole_intervals():
    from mango import addr

    net = pp.create_empty_network()
    bus = pp.create_bus(net, vn_kv=20)
    pp.create_gen(net, bus, p_mw=0.0, max_p_mw=10.0)
    pp.create_load(net, bus, p_mw=0.0)
    demand = pd.Series([4.0, 6.0, 5.0], index=pd.date_range(START, periods=3, freq="h"))
    behavior = PowerSystemsBehavior(
        net, {ComponentRef(LOAD, 0): demand}, end_s=3 * 3600.0
    )
    world = _world(behavior)
    load, gen = RoleAgent(), RoleAgent()
    load.add_role(ReportDemand(addr(world.addr, "gen")))
    gen.add_role(FollowDemand())
    world.register(load, suggested_aid="load", id=ComponentRef(LOAD, 0))
    world.register(gen, suggested_aid="gen", id=ComponentRef(THERMAL, 0))
    async with world:
        await world.step_until(3 * 3600.0)

    record = pd.DataFrame(behavior.record)
    assert list(record.t_s) == pytest.approx([0.0, 3600.0, 7200.0])
    assert list(record.dt_s) == pytest.approx([3600.0] * 3)
    assert list(record.generation_mw) == list(record.demand_mw) == [4.0, 6.0, 5.0]
    assert behavior.kpis()["imbalance_mwh"] == 0.0


async def test_fixed_step_announces_each_component_once():
    net = pp.create_empty_network()
    pp.create_sgen(net, pp.create_bus(net, vn_kv=20), p_mw=0.0, max_p_mw=40.0)
    series = pd.Series(
        [1.0, 0.5, 0.1, 0.8], index=pd.date_range(START, periods=4, freq="h")
    )
    ref = ComponentRef(RENEWABLE, 0)
    behavior = PowerSystemsBehavior(net, {ref: series})
    world = _world(behavior)
    agent, recorder = RoleAgent(), Recorder()
    agent.add_role(recorder)
    world.register(agent, suggested_aid="sg", id=ref)
    async with world:
        await world.step(step_size_s=3 * 3600.0)
        await world.step(step_size_s=3 * 3600.0)
    assert recorder.log == [(0.0, 40.0), (3 * 3600.0, pytest.approx(32.0))]


@pytest.mark.parametrize(
    "table, values",
    [(LOAD, [1.0, math.nan]), (LOAD, [-1.0, 1.0]), (RENEWABLE, [-0.5, 0.5])],
)
def test_series_values_must_be_finite_and_non_negative(table, values):
    net = pp.create_empty_network()
    bus = pp.create_bus(net, vn_kv=20)
    pp.create_load(net, bus, p_mw=1.0)
    pp.create_sgen(net, bus, p_mw=1.0)
    index = pd.date_range(START, periods=2, freq="h")
    with pytest.raises(ValueError, match="finite"):
        PowerSystemsBehavior(net, {ComponentRef(table, 0): pd.Series(values, index)})
    PowerSystemsBehavior(
        net, {ComponentRef(RENEWABLE, 0): pd.Series([0.0, 3.0], index)}
    )


async def test_generators_cannot_go_negative_without_min_p_mw():
    net = pp.create_empty_network()
    bus = pp.create_bus(net, vn_kv=20)
    pp.create_gen(net, bus, p_mw=1.0, max_p_mw=10.0)
    pp.create_sgen(net, bus, p_mw=1.0, max_p_mw=10.0)
    pp.create_storage(net, bus, p_mw=0.0, max_e_mwh=10.0, max_p_mw=5.0)
    behavior = PowerSystemsBehavior(net, start_datetime=START)
    world = _world(behavior)
    for table in (THERMAL, RENEWABLE, STORAGE):
        world.register(RoleAgent(), suggested_aid=table, id=ComponentRef(table, 0))
    async with world:
        for table in (THERMAL, RENEWABLE):
            with pytest.raises(ValueError):
                behavior.act(table, "regulate", -5.0)
            behavior.act(table, "regulate", 0.0)
        behavior.act(STORAGE, "regulate", -5.0)


async def test_rows_without_timeseries_honour_scaling():
    net, profiles = load_oberrhein()
    loads = profiles["load"]
    timeseries = {ComponentRef(LOAD, i): loads[i] for i in loads.columns[:10]}
    static = loads.columns[-1]
    expected_static = net.load.p_mw[static] * net.load.scaling[static]
    behavior = PowerSystemsBehavior(net, timeseries)
    world = _world(behavior)
    world.register(RoleAgent(), suggested_aid="pv", id=ComponentRef(RENEWABLE, 0))
    world.register(RoleAgent(), suggested_aid="static", id=ComponentRef(LOAD, static))
    async with world:
        await world.step(step_size_s=3600.0)
        assert behavior.observe("pv", "max_active_power") == 0.0
        assert behavior.observe("static", "active_power") == expected_static
    assert behavior.record[0]["generation_mw"] == 0.0


async def test_timeseries_from_profiles():
    from mango_energy_environments.environments.scheduling import (
        timeseries_from_profiles,
    )

    net, profiles = load_oberrhein(pv_scale=1.0)
    profiles["sgen"].iloc[0, 0] = -1e-5  # SimBench has such night-time values
    timeseries = timeseries_from_profiles(net, profiles)
    assert set(timeseries) == {
        *(ComponentRef(LOAD, i) for i in net.load.index),
        *(ComponentRef(RENEWABLE, i) for i in net.sgen.index),
    }
    assert timeseries[ComponentRef(RENEWABLE, 0)].iloc[0] == 0.0
    behavior = PowerSystemsBehavior(net, timeseries)
    world = _world(behavior)
    world.register(RoleAgent(), suggested_aid="pv", id=ComponentRef(RENEWABLE, 0))
    async with world:
        await world.step_until(12 * 3600.0)
        await world.step()
    noon = profiles["load"].index[12]
    in_service = net.load.in_service.astype(bool)
    assert behavior.observe("pv", "max_active_power") == pytest.approx(
        profiles["sgen"].at[noon, 0]
    )
    assert behavior.observe("pv", "demand_mw") == pytest.approx(
        profiles["load"].loc[noon, in_service].sum()
    )
