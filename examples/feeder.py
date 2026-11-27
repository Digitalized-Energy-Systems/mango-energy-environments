"""Feeder: a heat pump agent shifts heating into the PV hours, against the thermostat baseline."""

import asyncio

from mango import Agent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments.environments.feeder import flex_feeder


class HeatPumpAgent(Agent):
    """Heats with the PV surplus; otherwise only keeps a reserve of `reserve_kwh` in the tank."""

    def __init__(self, reserve_kwh=2.0):
        super().__init__()
        self.reserve_kwh = reserve_kwh
        self.k = None

    def on_step(self, env, clock, step_size_s):
        k = self.environment.interval_at(clock.time)
        if k is None or k == self.k:
            return
        self.k = k
        params = self.environment.observe(self.aid, "params")
        dt_h = self.environment.observe(self.aid, "dt_h")
        heat_kwh = self.environment.observe(self.aid, "state")["heat_kwh"]
        surplus = -self.environment.observe(self.aid, "residual")[0]
        missing_kwh = params["heat_demand"][k] * dt_h + self.reserve_kwh - heat_kwh
        draw = (
            surplus if surplus > 0 else max(0.0, missing_kwh / (params["cop"] * dt_h))
        )
        self.environment.act(self.aid, "regulate", -draw)


async def one_day(agent):
    feeder = flex_feeder()
    world = create_world(environment=DefaultEnvironment(behavior=feeder))
    if agent is not None:
        world.register(agent, suggested_aid="heat_pump", device="heat_pump")
    async with world:
        await world.step_until(feeder.steps * feeder.dt_s)
    return feeder.kpis()


async def main():
    thermostat = await one_day(None)
    agent = await one_day(HeatPumpAgent())
    for name in ("welfare_eur", "imbalance_kwh", "max_imbalance_kw", "unmet_heat_kwh"):
        print(
            f"{name:>18}  thermostat {thermostat[name]:8.2f}  agent {agent[name]:8.2f}"
        )

    assert agent["unmet_heat_kwh"] == 0.0
    assert agent["imbalance_kwh"] < thermostat["imbalance_kwh"]
    assert agent["welfare_eur"] > thermostat["welfare_eur"]


if __name__ == "__main__":
    asyncio.run(main())
