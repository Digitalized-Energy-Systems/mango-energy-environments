"""IntervalBehavior: settling, setpoints, binding by device name, public observations."""

import math

import numpy as np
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
    """Acts once per interval: on_step compares the public interval with the last one."""

    def __init__(self, plan):
        super().__init__()
        self.plan = plan
        self.seen = []

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        assert k == env.behavior.interval_at(clock.time)
        if k is not None and (not self.seen or self.seen[-1][0] != k):
            self.seen.append((k, self.port.observe("net")))
            if k in self.plan:
                self.port.act("regulate", self.plan[k])


async def test_settles_each_interval_with_the_setpoints_in_force():
    toy = Toy()
    world = create_world(environment=DefaultEnvironment(behavior=toy))
    agent = world.register(Sensing({0: 1.0, 2: 3.0}), suggested_aid="gen", device="gen")
    async with world:
        await world.step_until(3 * toy.dt_s)

    assert toy.k == 3 and toy.interval_at(3 * toy.dt_s) is None
    assert agent.port.observe("interval") is None
    assert toy.power["gen"] == [1.0, 1.0, 3.0]
    assert toy.net == [-2.0, -2.0, 0.0]
    assert agent.seen == [(0, None), (1, -2.0), (2, -2.0)]


async def test_a_second_agent_on_the_same_device_warns():
    toy = Toy()
    world = create_world(environment=DefaultEnvironment(behavior=toy))
    world.register(Agent(), suggested_aid="gen", device="gen")
    with pytest.warns(UserWarning, match="already bound to 'gen'"):
        world.register(Agent(), suggested_aid="gen2", device="gen")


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
    port = world.register(Agent(), suggested_aid="aggregator").port
    async with world:
        assert port.observe() == {}
        assert port.observe("residual") == [3.0, 3.0, 3.0]
        assert port.observe("prices") == [0.3, 0.3, 0.3]
        assert port.observe("dt_h") == 0.5
        with pytest.raises(KeyError, match="bound to no device"):
            port.observe("power")
        with pytest.raises(KeyError, match="no observation 'vm_pu'"):
            port.observe("vm_pu")
        with pytest.raises(KeyError):
            port.act("regulate", 1.0)
        with pytest.raises(KeyError):
            world.register(Agent(), suggested_aid="x", device="no-such-device")


async def test_setpoints_must_be_numbers():
    toy = Toy()
    world = create_world(environment=DefaultEnvironment(behavior=toy))
    world.register(Agent(), suggested_aid="gen", device="gen")
    async with world:
        for nan in (math.nan, np.array(math.nan), "nan"):
            with pytest.raises(ValueError, match="not a number"):
                toy.act("gen", "regulate", nan)
        with pytest.raises(ValueError, match="not a number"):
            toy.act("gen", "schedule", [1.0, math.nan])
        with pytest.raises(ValueError):
            toy.act("gen", "schedule", [1.0, "fast"])
        with pytest.raises(ValueError, match="regulate=None"):
            toy.act("gen", "regulate", None)
        with pytest.raises(ValueError, match="schedule"):
            toy.act("gen", "schedule", 1.0)
        assert toy.setpoints["gen"] is None and toy._plans["gen"] == {}


async def test_a_run_environment_refuses_a_second_world():
    toy = Toy()
    async with create_world(environment=DefaultEnvironment(behavior=toy)) as world:
        await world.step_until(3 * toy.dt_s)
    with pytest.raises(RuntimeError, match="fresh"):
        async with create_world(environment=DefaultEnvironment(behavior=toy)):
            pass


class Proposer(Agent):
    """Unbound: in interval k, proposes the setpoint k + 1 to the generator by message."""

    def __init__(self, receiver):
        super().__init__()
        self.receiver = receiver
        self.k = None

    def on_step(self, env, clock, step_size_s):
        k = self.port.observe("interval")
        if k is not None and k != self.k:
            self.k = k
            self.schedule_instant_message({"k": k}, self.receiver)


class Receiver(Agent):
    def __init__(self):
        super().__init__()
        self.log = []

    def handle_message(self, content, meta):
        self.log.append((content["k"], self.port.observe("interval")))
        self.port.act("regulate", content["k"] + 1.0)


async def test_a_message_sent_in_interval_k_is_handled_and_counts_in_k_plus_1():
    toy = Toy()
    world = create_world(environment=DefaultEnvironment(behavior=toy))
    receiver = world.register(Receiver(), suggested_aid="gen", device="gen")
    world.register(Proposer(receiver.addr), suggested_aid="proposer")
    async with world:
        await world.step_until(3 * toy.dt_s)
    assert receiver.log == [(0, 1), (1, 2), (2, None)]
    assert toy.power["gen"] == [0.0, 1.0, 2.0]
