"""pandapower scheduling: the load's agent reports each new demand, the generator's agent follows."""

import asyncio
from datetime import datetime

import pandapower as pp
import pandas as pd
from mango import Role, RoleAgent, addr
from mango.simulation.environment import DefaultEnvironment
from mango.simulation.world import create_world

from mango_energy_environments import (
    ComponentRef,
    Port,
    PowerSystemsBehavior,
    PowerUpdateInfo,
    install_agents,
)
from mango_energy_environments.network import LOAD, THERMAL


class ReportDemand(Role):
    """Bound to the load: sends every new demand to the generator's agent."""

    def __init__(self, generator):
        super().__init__()
        self.generator = generator

    def on_agent_event(self, event):
        if isinstance(event, PowerUpdateInfo):
            demand = self.context.service_of_type(Port).observe("max_active_power")
            self.context.schedule_instant_message(demand, self.generator)


class FollowDemand(Role):
    """Bound to the generator: sets it to every demand it receives."""

    def handle_message(self, content, meta):
        self.context.service_of_type(Port).act("regulate", content)


async def main():
    net = pp.create_empty_network()
    gen = pp.create_gen(net, pp.create_bus(net, vn_kv=20), p_mw=0.0, max_p_mw=10.0)
    load = pp.create_load(net, pp.create_bus(net, vn_kv=20), p_mw=4.0)
    start = datetime(2024, 1, 1)
    demand = pd.Series([4.0, 6.0, 5.0], index=pd.date_range(start, periods=3, freq="h"))

    behavior = PowerSystemsBehavior(
        net, {ComponentRef(LOAD, load): demand}, start_datetime=start, end_s=3 * 3600.0
    )
    world = create_world(
        start_time=0.0, environment=DefaultEnvironment(behavior=behavior)
    )

    def make_agent(entity):
        agent = RoleAgent()
        if entity.kind == LOAD:
            agent.add_role(ReportDemand(addr(world.addr, "gen-0")))
        elif entity.kind == THERMAL:
            agent.add_role(FollowDemand())
        return agent

    install_agents(world, make_agent)  # agent ids "gen-0", "load-0"
    async with world:
        await world.step_until(3 * 3600.0)

    print(behavior.observe("gen-0"), behavior.kpis())
    assert net.gen.at[gen, "p_mw"] == 5.0
    assert world.clock.time == 3 * 3600.0
    assert behavior.kpis()["imbalance_mwh"] == 0.0


if __name__ == "__main__":
    asyncio.run(main())
