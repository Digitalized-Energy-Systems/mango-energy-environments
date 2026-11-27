"""IntervalBehavior: settling, setpoints, binding by device name, public observations."""

import pytest
from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments.contract import EnvInfo, Kind
from mango_energy_environments.environments.interval import (
    IntervalBehavior,
    interval_vocabulary,
)

OBSERVATIONS, ACTIONS, PUBLIC = interval_vocabulary("kW", "EUR/kWh")


class Toy(IntervalBehavior):
    """A generator follows its setpoint (default 0); a load draws 3 kW."""

    info = EnvInfo(
        title="Toy",
        summary="Tests the interval base.",
        backend="none",
        requires="nothing",
        time="intervals",
        conventions="> 0 = feed-in",
        kinds={
            "gen": Kind("Generator.", OBSERVATIONS, ACTIONS),
            "load": Kind("Load.", OBSERVATIONS),
        },
        public=PUBLIC,
    )

    def __init__(self, steps=3):
        super().__init__({"gen": "gen", "load": "load"}, 0.5, steps, [0.3] * steps)

    def _settle(self, environment, k):
        gen = self.setpoints["gen"] or 0.0
        return {"gen": gen, "load": -3.0}, gen - 3.0, 0.1 * gen

    def _observe(self, device, name):
        if name == "residual":
            return [3.0] * (self.steps - self.k)
        return {}


class Sensing(Agent):
    """Acts once per interval: on_step compares interval_at(clock.time) with the last one."""

    def __init__(self, plan):
        super().__init__()
        self.plan = plan
        self.seen = []

    def on_step(self, env, clock, step_size_s):
        k = self.environment.interval_at(clock.time)
        if k is not None and (not self.seen or self.seen[-1][0] != k):
            self.seen.append((k, self.environment.observe(self.aid, "net")))
            if k in self.plan:
                self.environment.act(self.aid, "regulate", self.plan[k])


async def test_settles_each_interval_with_the_setpoints_in_force():
    toy = Toy()
    world = create_world(environment=DefaultEnvironment(behavior=toy))
    agent = world.register(Sensing({0: 1.0, 2: 3.0}), suggested_aid="gen", device="gen")
    async with world:
        await world.step_until(3 * toy.dt_s)

    assert agent.environment is toy
    assert toy.k == 3 and toy.interval_at(3 * toy.dt_s) is None
    assert toy.power["gen"] == [1.0, 1.0, 3.0]
    assert toy.net == [-2.0, -2.0, 0.0]
    assert agent.seen == [(0, None), (1, -2.0), (2, -2.0)]


async def test_schedule_then_last_value_stays_and_regulate_replaces_it():
    toy = Toy(steps=4)
    world = create_world(environment=DefaultEnvironment(behavior=toy))
    world.register(Agent(), suggested_aid="gen", device="gen")
    async with world:
        toy.act("gen", "schedule", [1.0, 2.0])
        await world.step_until(3 * toy.dt_s)
        toy.act("gen", "regulate", 0.5)
        await world.step_until(toy.dt_s)
    assert toy.power["gen"] == [1.0, 2.0, 2.0, 0.5]


async def test_public_observations_need_no_device():
    toy = Toy()
    world = create_world(environment=DefaultEnvironment(behavior=toy))
    aggregator = world.register(Agent(), suggested_aid="aggregator")
    async with world:
        assert aggregator.environment is toy
        assert toy.observe("aggregator") == {}
        assert toy.observe("aggregator", "residual") == [3.0, 3.0, 3.0]
        assert toy.observe("aggregator", "prices") == [0.3, 0.3, 0.3]
        assert toy.observe("aggregator", "dt_h") == 0.5
        with pytest.raises(KeyError, match="bound to no device"):
            toy.observe("aggregator", "power")
        with pytest.raises(KeyError):
            toy.act("aggregator", "regulate", 1.0)
        with pytest.raises(KeyError):
            world.register(Agent(), suggested_aid="x", device="no-such-device")
