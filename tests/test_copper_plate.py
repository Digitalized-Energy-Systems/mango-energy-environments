import numpy as np
import pandas as pd
import pytest
from mango import RoleAgent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments.environments.copper_plate import CopperPlateBehavior
from mango_energy_environments.network import (
    LOAD,
    RENEWABLE,
    STORAGE,
    THERMAL,
    Component,
    Network,
    connection_graph,
)

T = 3


def flat(v):
    return np.full(T, float(v))


@pytest.fixture
def network():
    return Network(
        time_index=pd.date_range("2024-01-01", periods=T, freq="h"),
        components={
            "g0": Component(THERMAL, "b0", flat(0), flat(10), cost=(20.0, 0.1)),
            "l0": Component(LOAD, "b0", flat(4), np.array([4.0, 6.0, 8.0])),
            "w1": Component(RENEWABLE, "b1", flat(0), np.array([1.0, 2.0, 3.0])),
            "g2": Component(THERMAL, "b2", flat(0), flat(5)),
        },
        lines=[("b0", "b1")],
    )


class _Agent:
    def __init__(self, aid):
        self.aid = aid

    def service_of_type(self, *_):
        pass


def bind_all(network):
    """One agent per component, agent id = component id."""
    behavior = CopperPlateBehavior(network)
    for cid in network.components:
        behavior.install(_Agent(cid), id=cid)
    return behavior


def test_connection_graph(network):
    g = connection_graph(network)
    assert set(map(frozenset, g.edges)) == {
        frozenset(e) for e in [("g0", "l0"), ("g0", "w1"), ("l0", "w1")]
    }
    assert "g2" in g and g.degree("g2") == 0  # bus b2 has no line


async def test_observe_act_balance_in_world(network):
    behavior = CopperPlateBehavior(network)
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    gen = world.register(RoleAgent(), suggested_aid="gen", id="g0")
    load = world.register(RoleAgent(), suggested_aid="load", id="l0")
    world.register(RoleAgent(), suggested_aid="other")  # no component: ignored

    assert behavior.observe(gen.aid, "statics") == {
        "kind": THERMAL,
        "bus": "b0",
        "cost": (20.0, 0.1),
    }
    np.testing.assert_array_equal(behavior.observe(load.aid, "demand"), [4.0, 6.0, 8.0])

    behavior.act(gen.aid, "set_schedule", [4.0, 5.0, 9.0])
    np.testing.assert_array_equal(behavior.balance(), [[0.0, -1.0, 1.0], [0, 0, 0]])

    with pytest.raises(ValueError):
        behavior.act(gen.aid, "set_schedule", [1.0])
    with pytest.raises(KeyError):
        world.register(RoleAgent(), suggested_aid="bad", id="nope")


async def test_bus_agent(network):
    behavior = CopperPlateBehavior(network)
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    bus = world.register(RoleAgent(), suggested_aid="b0", bus="b0")

    assert behavior.observe(bus.aid, "components") == ["g0", "l0"]
    np.testing.assert_array_equal(
        behavior.observe(bus.aid, "demand", "l0"), [4.0, 6.0, 8.0]
    )
    everything = bus.port.observe()  # one dict per component
    assert set(everything) == {"g0", "l0"}
    np.testing.assert_array_equal(everything["l0"]["demand"], [4.0, 6.0, 8.0])
    behavior.act(bus.aid, "set_schedule", [4.0, 6.0, 8.0], "g0")
    np.testing.assert_array_equal(behavior.balance()[0], [0.0, 0.0, 0.0])

    with pytest.raises(ValueError):  # several components: cid required
        behavior.observe(bus.aid, "p_max")
    with pytest.raises(KeyError):  # not at this bus
        behavior.act(bus.aid, "set_schedule", flat(1), "g2")
    with pytest.raises(KeyError):
        world.register(RoleAgent(), suggested_aid="bad", bus="nope")


def test_act_rejects_infeasible_schedules(network):
    behavior = bind_all(network)
    for bad in (
        [1000.0, 0, 0],
        [-1.0, 0, 0],
        [np.nan, 0, 0],
        [np.inf, 0, 0],
        ["0.5", 0, 0],
        [None, 0, 0],
    ):
        with pytest.raises(ValueError):
            behavior.act("g0", "set_schedule", bad)
    with pytest.raises(ValueError):  # a load only takes its demand
        behavior.act("l0", "set_schedule", flat(0))
    behavior.act("g0", "set_schedule", flat(10) + 1e-12)  # rounding noise passes
    assert "g0" in behavior.schedules


def storage_network(**params):
    return Network(
        pd.date_range("2024-01-01", periods=T, freq="h"),
        {"s": Component(STORAGE, "b", flat(-1), flat(1), params=params)},
        [],
    )


def test_storage_schedule_must_respect_energy():
    behavior = bind_all(
        storage_network(
            p_nom=1.0,
            max_hours=1.0,
            state_of_charge_initial=0.0,
            efficiency_store=0.9,
            efficiency_dispatch=0.9,
        )
    )
    with pytest.raises(ValueError):  # empty: nothing to discharge
        behavior.act("s", "set_schedule", [1.0, 1.0, 1.0])
    with pytest.raises(ValueError):  # 1.8 MWh stored > 1 MWh capacity
        behavior.act("s", "set_schedule", [-1.0, -1.0, 0.0])
    behavior.act("s", "set_schedule", [-1.0, 0.81, 0.0])  # 0.9 MWh in, 0.9 MWh out
    with pytest.raises(ValueError):
        behavior.act("s", "set_schedule", [-1.0, 0.82, 0.0])
    bind_all(storage_network()).act("s", "set_schedule", flat(1))  # no energy data


def test_observe_and_act_copy_arrays(network):
    behavior = bind_all(network)
    for cid, name in (("w1", "p_max"), ("w1", "p_min"), ("l0", "demand")):
        behavior.observe(cid, name)[:] = -99
    np.testing.assert_array_equal(network.components["w1"].p_max, [1.0, 2.0, 3.0])
    np.testing.assert_array_equal(network.components["w1"].p_min, flat(0))
    np.testing.assert_array_equal(network.components["l0"].p_max, [4.0, 6.0, 8.0])
    schedule = flat(5)
    behavior.act("g0", "set_schedule", schedule)
    schedule[:] = 0
    np.testing.assert_array_equal(behavior.schedules["g0"], flat(5))


def test_component_binds_to_one_agent(network):
    behavior = CopperPlateBehavior(network)
    behavior.install(_Agent("a"), id="g0")
    with pytest.raises(ValueError):
        behavior.install(_Agent("b"), id="g0")
    with pytest.raises(ValueError):
        behavior.install(_Agent("c"), bus="b0")


def test_islands_balance_separately(network):
    behavior = bind_all(network)
    assert behavior.islands == [["g0", "l0", "w1"], ["g2"]]
    behavior.act("g2", "set_schedule", [4.0, 5.0, 5.0])  # b2 has no line to l0
    np.testing.assert_array_equal(behavior.balance(), [[-4, -6, -8], [4, 5, 5]])
    assert behavior.kpis()["max_abs_imbalance_mw"] == 8.0


def test_kpis_use_cost_and_step_length():
    net = Network(
        pd.date_range("2024-01-01", periods=2, freq="30min"),
        {
            "g": Component(THERMAL, "b", np.zeros(2), np.full(2, 10.0), (20.0, 0.1)),
            "d": Component(LOAD, "b", np.array([4.0, 6.0]), np.array([4.0, 6.0])),
        },
        [],
    )
    behavior = bind_all(net)
    behavior.act("g", "set_schedule", [5.0, 5.0])
    assert behavior.kpis() == {
        "max_abs_imbalance_mw": 1.0,
        "shortfall_mwh": 0.5,
        "surplus_mwh": 0.5,
        "cost_eur": pytest.approx(2 * (20 * 5 + 0.1 * 25) * 0.5),
    }


def test_time_is_public(network):
    behavior = bind_all(network)
    assert behavior.observe("nobody", "dt_h") == 1.0
    np.testing.assert_array_equal(
        behavior.observe("g0", "time_index"), network.time_index.to_numpy()
    )
    assert {"time_index", "dt_h"} <= set(behavior.observe("g0"))
    uneven = pd.DatetimeIndex(
        ["2024-01-01 00:00", "2024-01-01 01:00", "2024-01-01 03:00"]
    )
    with pytest.raises(ValueError, match="evenly"):
        CopperPlateBehavior(Network(uneven, {}, []))


def test_network_rejects_arrays_of_the_wrong_length():
    with pytest.raises(ValueError, match="one value per time step"):
        Network(
            pd.date_range("2024-01-01", periods=T, freq="h"),
            {"d": Component(LOAD, "b", np.array([5.0]), np.array([5.0]))},
            [],
        )


def test_network_rejects_p_min_above_p_max():
    with pytest.raises(ValueError, match=r"'pv'.*p_min > p_max at step 1"):
        Network(
            pd.date_range("2024-01-01", periods=T, freq="h"),
            {"pv": Component(RENEWABLE, "b", flat(0), np.array([1.0, -1e-6, 0.0]))},
            [],
        )


def test_slice_cuts_the_horizon(network):
    day = network.slice(1, 3)
    assert day.time_index.equals(network.time_index[1:3]) and day.lines == network.lines
    assert day.components["l0"].p_max.tolist() == [6.0, 8.0]
    assert day.components["g0"].cost == (20.0, 0.1)
    day.components["l0"].p_max[:] = 0
    day.components["g0"].params["carrier"] = "x"
    assert network.components["l0"].p_max.tolist() == [4.0, 6.0, 8.0]
    assert network.components["g0"].params == {}
    assert CopperPlateBehavior(day).dt_h == 1.0
    with pytest.raises(ValueError, match="no time step"):
        network.slice(3, 5)


async def test_bus_agent_with_one_component_gets_dict_per_component(network):
    behavior = CopperPlateBehavior(network)
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    bus = world.register(RoleAgent(), suggested_aid="b1", bus="b1")
    everything = bus.port.observe()
    assert list(everything) == ["w1"]
    np.testing.assert_array_equal(everything["w1"]["p_max"], [1.0, 2.0, 3.0])
    np.testing.assert_array_equal(bus.port.observe("p_max"), [1.0, 2.0, 3.0])


async def test_errors_name_the_problem(network):
    behavior = CopperPlateBehavior(network)
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    nobody = world.register(RoleAgent(), suggested_aid="nobody")
    bus = world.register(RoleAgent(), suggested_aid="b0", bus="b0")
    gen = world.register(RoleAgent(), suggested_aid="gen", id="g2")
    with pytest.raises(KeyError, match="not bound"):
        nobody.port.act("set_schedule", flat(0))
    with pytest.raises(KeyError, match="not bound"):
        nobody.port.observe("components")
    with pytest.raises(KeyError, match="no observation 'pmax'"):
        bus.port.observe("pmax")
    with pytest.raises(KeyError, match="no observation 'demand'"):
        gen.port.observe("demand")  # a load's observation


def test_time_index_is_datetime64_for_a_tz_aware_index():
    index = pd.date_range("2024-01-01", periods=T, freq="h", tz="Europe/Berlin")
    behavior = CopperPlateBehavior(Network(index, {}, []))
    times = behavior.observe("nobody", "time_index")
    assert times.dtype.kind == "M"
    assert times[0] == np.datetime64("2023-12-31T23:00")  # UTC
