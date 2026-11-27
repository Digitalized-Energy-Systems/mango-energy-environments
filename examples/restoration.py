"""monee restoration: a branch fails, node agents hear about it, a load is shed. Needs Gurobi."""

import asyncio

from mango import Role, RoleAgent

from mango_energy_environments import (
    BranchFailureEvent,
    Failure,
    create_small_benchmark_restoration_world,
    install_agents,
)


class FailureWatcher(Role):
    def __init__(self):
        super().__init__()
        self.failures = []

    def on_global_event(self, event):
        if isinstance(event, BranchFailureEvent):
            self.failures.append(event.branch_id)


async def main():
    world = create_small_benchmark_restoration_world(seed=0)
    behavior = world.environment.behavior
    watcher = FailureWatcher()

    def make_agent(entity):
        if entity.kind == "branch":
            return None
        agent = RoleAgent()
        if entity.aid == "node-0":
            agent.add_role(watcher)
        return agent

    install_agents(world, make_agent)
    load = next(
        c.tid for c in behavior.net.childs if type(c.model).__name__ == "PowerLoad"
    )
    failing = behavior.net.branches[2].id

    async with world:
        behavior.schedule_failure(world, Failure(delay_s=2.0, branch_ids=[failing]))
        world[load].port.act("regulate", 0.5)
        await world.step_until(10.0)
        behavior.flush_energy_flow()

    print(behavior.kpis())
    assert watcher.failures == [failing]


if __name__ == "__main__":
    asyncio.run(main())
