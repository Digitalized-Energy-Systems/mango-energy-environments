"""Every environment fulfils the contract (contract.py) and matches what its ``info`` declares.

A new environment adds one factory to ``FACTORIES``.
"""

import math

import numpy as np
import pandas as pd
import pytest
from mango import RoleAgent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

import mango_energy_environments.environments.restoration.multi_energy_monee as restoration
from mango_energy_environments import (
    Component,
    CopperPlateBehavior,
    Network,
    Port,
    PowerSystemsBehavior,
    RestorationEnvironmentBehavior,
    fetch_example_net,
    install_agents,
)
from mango_energy_environments.contract import UNITS
from mango_energy_environments.network import LOAD, RENEWABLE, STORAGE, THERMAL
from tests import test_ev_mobility, test_feeder, test_multi_energy, test_power_flow
from tests.test_interval import Toy


class _PassThroughPhysics:
    """Stands in for monee's stepper: every step 'solves' to the live net (no solver)."""

    failed = False

    def __init__(self, net):
        self.network, self.result = net, self

    def step(self, dt_h):
        return self


def _copper_plate(request):
    one = np.ones(3)
    return CopperPlateBehavior(
        Network(
            pd.date_range("2024-01-01", periods=3, freq="h"),
            {
                "g": Component(THERMAL, "b0", 0 * one, 10 * one),
                "w": Component(RENEWABLE, "b0", 0 * one, one),
                "s": Component(STORAGE, "b1", -one, one),
                "d": Component(LOAD, "b1", one, one),
            },
            [("b0", "b1")],
        )
    )


def _scheduling(request):
    net, *_ = request.getfixturevalue("five_bus_net")
    return PowerSystemsBehavior(net)


def _restoration(request):
    request.getfixturevalue("monkeypatch").setattr(
        restoration, "create_physics_stepper", lambda net, **_: _PassThroughPhysics(net)
    )
    return RestorationEnvironmentBehavior(fetch_example_net())


FACTORIES = {
    "copper_plate": _copper_plate,
    "scheduling": _scheduling,
    "restoration": _restoration,
    "interval_base": lambda request: Toy(),
    "feeder": test_feeder.contract_behavior,
    "power_flow": test_power_flow.contract_behavior,
    "multi_energy": test_multi_energy.contract_behavior,
    "ev_mobility": test_ev_mobility.contract_behavior,
}


@pytest.fixture(params=FACTORIES)
def behavior(request):
    return FACTORIES[request.param](request)


def test_info_is_complete(behavior):
    info = type(behavior).info
    assert all(
        (
            info.title,
            info.summary,
            info.backend,
            info.requires,
            info.time,
            info.conventions,
        )
    )
    quantities = [
        q
        for kind in info.kinds.values()
        for q in (*kind.observations.values(), *kind.actions.values())
        if q is not None
    ] + [*info.kpis.values(), *info.public.values()]
    for q in quantities:
        assert q.unit in UNITS and q.doc, q
    assert all(q.better in ("lower", "higher") for q in info.kpis.values())
    assert {e.kind for e in behavior.entities()} <= set(info.kinds)


async def test_bindings_match_info(behavior):
    info = type(behavior).info
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )
    unbound = world.register(RoleAgent(), suggested_aid="unbound")  # binds nothing
    entities = behavior.entities()
    agents = install_agents(world, lambda e: RoleAgent())
    assert len(agents) == len(entities) == len({e.aid for e in entities})

    async with world:
        assert unbound.port.observe() == {}
        for e in entities:
            kind = info.kinds[e.kind]
            port = agents[e.aid].port
            assert agents[e.aid].service_of_type(Port) is port  # how roles reach it
            observation = behavior.observe(e.aid)
            if not kind.passthrough:
                assert set(observation) == {*kind.observations, *info.public}, e
            np.testing.assert_equal(port.observe(), observation)
            for name, value in observation.items():
                np.testing.assert_equal(port.observe(name), value)
            for action, q in kind.actions.items():
                if (
                    q is not None
                    and q.high is not None
                    and behavior.has_action(e.aid, action)
                ):
                    with pytest.raises(ValueError):
                        behavior.act(e.aid, action, q.high + 1)
            assert not behavior.has_action(e.aid, "no-such-action")
            with pytest.raises(KeyError):
                behavior.act(e.aid, "no-such-action", 0)

        assert behavior.observe("unbound") == {}
        with pytest.raises(KeyError):
            behavior.observe(
                "unbound", next(iter(info.kinds[entities[0].kind].observations))
            )
        for name, value in behavior.observe(entities[0].aid).items():
            if name in info.public:
                np.testing.assert_equal(behavior.observe("unbound", name), value)
        kpis = behavior.kpis()
        assert set(kpis) == set(info.kpis)
        assert all(isinstance(v, float) for v in kpis.values())


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, None, "0.5"])
def test_bounds_check_rejects_values_that_are_not_finite_numbers(request, bad):
    behavior = FACTORIES["restoration"](request)
    with pytest.raises(ValueError, match="not a number"):
        behavior._check_bounds("child", "regulate", bad)
