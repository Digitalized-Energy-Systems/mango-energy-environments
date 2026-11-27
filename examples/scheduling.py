"""pandapower scheduling: the load's agent follows its demand timeseries with the generator."""

import asyncio
from datetime import datetime

import pandapower as pp
import pandas as pd
from mango import Role, RoleAgent
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments import (
    ComponentRef,
    PowerSystemsBehavior,
    PowerUpdateInfo,
    install_agents,
)
from mango_energy_environments.network import LOAD


class FollowDemand(Role):
    """Bound to the load: on every demand update, set the generator to the new demand."""

    def __init__(self, behavior):
        super().__init__()
        self.behavior = behavior

    def on_agent_event(self, event):
        if isinstance(event, PowerUpdateInfo):
            demand = self.behavior.observe(self.context.aid, "max_active_power")
            self.behavior.act("gen-0", "regulate", demand)


async def main():
    net = pp.create_empty_network()
    gen = pp.create_gen(net, pp.create_bus(net, vn_kv=20), p_mw=0.0, max_p_mw=10.0)
    load = pp.create_load(net, pp.create_bus(net, vn_kv=20), p_mw=4.0)
    start = datetime(2024, 1, 1)
    demand = pd.Series([4.0, 6.0, 5.0], index=pd.date_range(start, periods=3, freq="h"))

    behavior = PowerSystemsBehavior(
        net, {ComponentRef(LOAD, load): demand}, start_datetime=start
    )
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )

    def make_agent(entity):
        agent = RoleAgent()
        if entity.kind == LOAD:
            agent.add_role(FollowDemand(behavior))
        return agent

    install_agents(world, make_agent)  # agent ids "gen-0", "load-0"
    async with world:
        await world.step_until(2 * 3600.0)

    print(behavior.observe("gen-0"))
    assert net.gen.at[gen, "p_mw"] == 5.0


if __name__ == "__main__":
    asyncio.run(main())
